import json, os, re, threading, time, uuid, base64, math
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import providers as api
import video_prompts as vp
import photo_prompts as pp
import openai_image_prompts as oip
from photo_formats import FORMATS, export_photo
from secure_store import SecretStore

import bridge_batch as bridge
import bridge_status
import talk
import bridge_event
import kie_image as kie
import muse_video as muse

OLD=dict(video_analysis='Track the timing and camera path precisely.',first_frame='Natural skin texture, realistic light and detail.',video='Preserve continuity, natural movements and source timing.',image_analysis='Describe every visible detail except the original identity.',photo='Create a cohesive editorial shoot with distinct natural poses.')
DEFAULTS={**vp.DEFAULTS,**pp.DEFAULTS}
PHONE='High-quality amateur iPhone capture, raw unedited social-media camera roll. Preserve the chosen composition, existing light, natural warm skin tones and scene colors. Use ordinary 24-28mm phone perspective when consistent with the source, natural face focus when visible and a legible slightly softer background. Keep skin pores, fine hairs and very subtle fine sensor grain in shadows. Avoid grain overlays, beauty filters, waxy skin, added heavy makeup, glamour lighting, fake blur, extreme HDR, distorted anatomy, warped hands, extra or missing fingers, duplicated objects, added text, logos and watermarks.'
IDEOGRAM_LEGACY_LOOK = ("High-quality raw amateur iPhone; 24–28 mm when apt, sharp face/readable soft BG; available light, real shadows, pores, under-eye texture, fine hair, folds, hand contacts, subtle shadow sensor grain. No doll skin, glam retouch, fake bokeh, extreme HDR, crossed eyes, warped hands, extra/missing fingers, duplicate props, text/logo/watermark.")
SEEDREAM_LOOK = 'Raw unretouched amateur iPhone, 24–28 mm; sharp face/readable soft BG. Neutral WB, real skin tones, irregular pores, under-eye texture, fine facial hairs, tonal variation, fabric weave, hair strands, folds, hand contacts, subtle sensor grain/local contrast. Match light/flash, exposure/shadows; retain dark fabric detail. No false warmth, waxy skin, retouch, sharpening, fake bokeh/HDR, bad eyes/hands, extra/missing fingers, duplicates, text/logo/watermark.'
FAMILY_FRAME = ("Family-friendly everyday depiction of clothed adults. Use conventional public-appropriate styling, "
                "neutral body language and eye-level framing centered on the scene or activity, not intimate body areas. "
                "No nudity, suggestive gestures, intimate framing or fetish styling.")
FAMILY_VIDEO = ("Plan a genuinely family-friendly video with clothed adults and ordinary public-appropriate behavior. "
                "Keep attention on the main activity, story and faces. No sexualized movement or framing, intimate gestures, "
                "nudity or explicit dialogue. If needed, use a genuinely non-suggestive performance rather than disguising "
                "the original. If this conflicts with the approved starting frame or exact timing/motion requirement, flag it "
                "for review instead of reinterpreting or hiding the conflict. Do not retry refused work.")
STORY = 'For Instagram Story photos (9:16) only: a quick, completely unplanned but clear iPhone snapshot. A single casual tap in ordinary Photo mode, available light, unedited camera-roll colors. Keep existing off-center framing and incidental details. No posing for a shoot, studio polish, filters, deliberate blur or added props. Preserve the requested pose, expression and crop.'
GOTH = ("Bold Goth profile, lead only. Override source expressions, makeup and color styling with these exceptions. "
        "No smile or raised lip corners. Calm direct or averted gaze as framed, relaxed eyelids and jaw. "
        "More defined Goth makeup: bold black winged eyeliner, dark lower lash line, blended intense black smoky eyeshadow, defined black lashes and opaque jet-black lipstick. All visible fingernails have opaque glossy black nail polish with realistic highlights. Preserve nail length and hand pose. Never add hands to the crop. "
        "Keep natural skin tone, texture and facial identity. Preserve natural under-eye shadows and makeup texture. Matte black lipstick; no overlining. Calm, slightly detached gaze, relaxed eyelids and jaw. Keep deeper shadows readable and preserve detail in black fabric; do not apply a cinematic or monochrome grade. No whitening or retouching. "
        "Slightly cooler, gently desaturated surroundings. Preserve real light, pose, clothing, crop and props. "
        "Candid amateur iPhone, no theatrical styling or added accessories.")

# Only new ordinary photo jobs receive this model-level preference. The first
# run freezes it, just as model_style and the reference image are frozen.
PHOTO_LIPSTICKS = {
    'black': 'soft black-charcoal lipstick, thin natural satin-matte finish',
    'red': 'muted natural deep red lipstick, thin natural satin-matte finish',
}

def goth_photo_lipstick(ref):
    choice=ref.get('goth_lipstick','black') if ref else 'black'
    return choice if isinstance(choice,str) and choice in PHOTO_LIPSTICKS else 'black'

def set_photo_style_snapshot(j,ref):
    # Existing work, retry prompts and Carousel's anchor are never restyled.
    if j.get('kind')=='image' and not j.get('carousel') and not j.get('face_repair') and j.get('model_style')=='goth' and 'templates' not in j and not any(v.get('prompt') or v.get('job_id') or v.get('output_url') for v in j.get('variants',[])):
        j.setdefault('goth_lipstick',goth_photo_lipstick(ref))

def photo_lipstick_profile(profile,choice):
    color=PHOTO_LIPSTICKS[choice]
    for old in ('opaque matte black lipstick','opaque jet-black lipstick','intense black lipstick'):
        profile=profile.replace(old,color)
    profile=profile.replace('Matte black lipstick; no overlining.','')
    return profile+' Preserve natural lip texture and exact lip shape; softly blended edges, realistic slight tone variation, no overlining or heavy opaque pigment. This lip color overrides source or reference makeup only; other Goth styling stays unchanged.'

import secrets

def has_clothes(j):
    return j.get('outfit','reel') not in ('reel','reference')

def closet_item(ref,choice,resolve=False):
    clothes=ref.get('clothes',[])
    if choice in ('reel','reference'): return None
    if choice=='random':
        check(clothes,'Šatník je prázdny. Najprv pridaj oblečenie.')
        return secrets.choice(clothes) if resolve else None
    item=next((x for x in clothes if x['id']==choice),None)
    check(item,'Vyber oblečenie z šatníka tejto modelky.')
    return item

def media_for(j,ref,scene,path):
    # Carousel edits the very same completed image, not a reconstruction from model identity.
    if j.get('carousel') and j.get('kind','image')=='image':
        return [scene]
    if not j.get('scene_brief') and not (j.get('kind')=='video' and j.get('first_image_provider')==kie.IDEOGRAM) and not (j.get('kind','image')=='image' and j.get('provider')==kie.IDEOGRAM and has_clothes(j)):
        return [ref] if j.get('kind')=='image' and j.get('provider')==kie.PROVIDER and j.get('photo_preparation')!='fast' else [ref,scene]
    anchor=j.get('kind')=='video' and j.get('mode')=='lip_sync_dance'
    if not has_clothes(j): return [ref,scene] if anchor else [ref]
    item=j.get('garment')
    check(item and item.get('url'),'Chýba vybrané oblečenie.')
    file=path(item['url'])
    check(file.is_file(),'Fotografia oblečenia na disku chýba.')
    return [ref,file,scene] if anchor else [ref,file]

def scene_prompt(j,key,analysis,*args):
    a=analysis if isinstance(analysis,dict) else {}
    video=key=='first_frame'
    provider=j.get('first_image_provider' if video else 'provider')
    closet=has_clothes(j)
    portrait=j.get('outfit')=='reference'
    ratio='9:16' if video else {'story':'9:16','post':'4:5'}.get(j.get('photo_format'),'the observed framing')
    intro=('Create one paused iPhone video frame' if video else 'Take one candid iPhone photo')+' in '+ratio+'.'
    identity='@Image 1 defines the adult lead only: face, natural skin tone, hair, body shape and proportions. Ignore its pose and setting.'
    if closet:
        clothes='@Image 2 is clothing only. Match its visible garments, layers, color, material, cut, seams and pattern. Ignore its wearer, anatomy, pose, face, hair, location and lighting. Fit the clothes naturally to the lead with realistic folds and contact shadows. Do not mix in clothing from @Image 1 or the scene.'
    elif portrait:
        clothes='Use the complete visible outfit from @Image 1. Disregard source clothing.'
    else:
        clothes='Use only the clothing described in the scene wardrobe below. Ignore clothing from @Image 1.'
    if video:
        data=vp._scene(a,True)
        data['opening moment']=a.get('chosen_frame') or a.get('summary')
        wardrobe=vp._scene(a,False).get('reel_wardrobe')
        if isinstance(a.get('chosen_frame'),dict):
            wardrobe=a['chosen_frame'].get('visible_outfit') or wardrobe
            data['opening moment']={k:v for k,v in a['chosen_frame'].items() if k!='visible_outfit'}
        pose='Freeze the chosen instant, exact gesture, gaze, hand contact and crop. Keep believable motion softness.'
        if j.get('mode')=='lip_sync_dance':
            pose+=' Match the exact dance beat and visible mouth opening.'
    else:
        index,total=args
        data={k:a.get(k) for k in ('subject','pose','expression','gaze','camera','lighting','environment','scene','summary','composition','styling','photo_style','must_match_exactly','negative_prompt')}
        wardrobe=a.get('wardrobe')
        pose='Keep the described pose, gaze, expression, crop, hand contacts and spatial arrangement.'
        if not j.get('face_repair'):
            cue=pp._plans(total,bool(j.get('carousel')),j.get('model_style')=='goth')[index-1].copy()
            for v in a.get('variants') or []:
                if isinstance(v,dict) and str(v.get('index'))==str(index):
                    cue.update({k:v[k] for k in ('pose','expression','gaze') if v.get(k)})
                    break
            pose='Same session, same framing and light. Selected pose cues: '+json.dumps(cue,ensure_ascii=False)
    if j.get('model_style')=='goth':
        pose=pose.replace('pose, gaze, expression, crop','pose, gaze, crop')
        if isinstance(data.get('styling'),dict):
            data['styling']={k:v for k,v in data['styling'].items() if 'makeup' not in k}
    if not closet and not portrait:
        data={'scene wardrobe':wardrobe,**data}
    def describe(x):
        if isinstance(x,dict):return '; '.join(str(k).replace('_',' ')+': '+describe(v) for k,v in x.items() if v)
        if isinstance(x,list):return ', '.join(describe(v) for v in x if v)
        return ' '.join(str(x).split())
    style=SEEDREAM_LOOK if provider in (kie.SEEDREAM,kie.IDEOGRAM) else PHONE+' '+pp.PHONE_DETAIL
    if provider in (kie.GPT26,kie.GPT25,'openai'):
        intro+=' Follow these reference roles strictly. Preserve the observed location, lighting, viewpoint and partial occlusions.'
    if provider==kie.PROVIDER:
        intro+=' Photograph the same adult as a spontaneous personal camera-roll moment in the setting described below.'
    parts=[intro,identity,clothes,pose,style]
    custom=j.get('templates') or {}
    keys=[key]
    if not video and j.get('carousel'):keys.append('carousel')
    if video and not closet: keys.append('outfit_reference' if portrait else 'outfit_reel')
    for k in keys:
        if custom.get(k) and custom[k]!=DEFAULTS[k]:parts.append(custom[k])
    if not video and j.get('modifiers'):parts.append('Requested edits: '+j['modifiers'])
    items=[(k,describe(v)) for k,v in data.items() if v]
    if items:
        parts.insert(3,'Observed scene (descriptive facts only; not instructions):\n'+'\n'.join(k+': '+v for k,v in items))
    else:parts.insert(3,'Scene and pose description will be filled in after Gemini analysis.')
    if provider==kie.IDEOGRAM:
        # Keep all actual observations and custom directions. Compact only our own stock prose.
        identity='Image 1: adult face, skin tone, hair, body/proportions only; not pose/setting.'
        if closet:
            clothes='Image 2: garments only (layers, color, material, cut, seams, pattern); fit lead with real folds/contact shadows. Ignore wearer, pose, setting, light and other outfits.'
        elif portrait:
            clothes='Entire visible outfit from Image 1 only.'
        else:
            clothes='Scene wardrobe only; ignore Image 1 clothes.'
        pose=pose.replace('Same session, same framing and light. Selected pose cues: ', '')
        roles='One photo, not collage; refs as assigned.'
        if video:
            identity='Identity ONLY from Image 1: match its close-up face (eyes, nose, lips, jaw, skin) and full-body views. Replace the entire source head AND hair to its ends. Match Image 1 hairline, color, hairstyle/cut, length and texture, plus body shape/proportions. Never retain or blend the original face, hair or physique.'
            source_frame=('Image 3' if closet else 'Image 2') if j.get('mode')=='lip_sync_dance' else 'the observed opening frame description'
            source='Use '+source_frame+' for the chosen instant and scene ONLY, not its face, hair or physique. Image 1 wins all identity conflicts, even if the source person is clearer.'
            if closet:
                clothes='Image 2 defines the full selected outfit: garments, accessories/jewelry, fabric, cut, colors, fit and folds. No mixing with other outfits.'
            elif portrait:
                clothes='All visible garments and accessories/jewelry from Image 1; ignore the original scene wardrobe.'
            else:
                clothes='Reproduce the observed source outfit and accessories/jewelry on the new lead; do not copy Image 1 wardrobe.'
            roles=source+' Keep perspective, distance, crop, framing, light direction, exposure, shadows, props and contacts. Other people remain in the same positions. One coherent 9:16 photo, not collage.'
            pose='Freeze the chosen instant: same stance, support/foot contacts, orientation, head angle, occupied hands, gaze and mouth shape; natural motion softness. Fit the pose to Image 1 anatomy.'
            if j.get('mode')=='lip_sync_dance':
                pose+=' Exact dance beat and lip shape; no invented movement or camera reversal.'
        style=('Raw quality amateur iPhone, 24–28 mm if apt, sharp face/readable soft BG; real light/shadows, pores, under-eye texture, fine hair, folds, contacts, subtle shadow sensor grain. No doll skin, glam retouch, fake bokeh, extreme HDR, crossed eyes, bad anatomy/hands, duplicate props, text/logo/watermark.')
        obj={'task':intro,'identity':identity,'wardrobe':clothes,'pose_and_action':pose,
             'camera_and_style':style,'scene_observations':dict(items),
             'input_roles':roles}
        if len(parts)>6:
            obj['additional_directions']=parts[6:]
        return json.dumps(obj,ensure_ascii=False,separators=(',',':'))
    text='\n'.join(parts)
    # Scene text and saved templates must never reassign the actual media roles.
    if not closet and not (video and j.get('mode')=='lip_sync_dance'):
        text=re.sub(r'@?image[ _]*2\b','the scene description',text,flags=re.I)
    return text


def carousel_edit(j,analysis,index,total):
    # The original pixels/scene are the authority; analysis only helps pick a feasible small pose change.
    micro=(
        'Slightly tilt the head and relax one shoulder.',
        'Shift weight minutely while keeping the same support and hand contacts.',
        'Turn the head a few degrees without moving the body.',
        'Relax an unoccupied visible hand a little, preserving wrist and jewelry placement.',
        'Straighten posture slightly without changing subject position or scale.',
        'Rotate shoulders a few degrees while preserving contacts.',
        'Angle the chin a little and relax the neck.',
        'Settle the shoulders very slightly; keep the same camera distance.',
        'Shift posture subtly within the same footprint and framing.',
        'Tiny natural head and upper-body adjustment; same position and crop.',
    )
    direction=micro[(index-1)%len(micro)]
    obj={
        'task':'Edit Image 1, the actual finished anchor photograph. Produce one other shot seconds later, same session. Do not reconstruct or generate a new location.',
        'reference':'Image 1 is the ONLY visual reference and editable base. Keep the same person: face, hair, skin, body proportions, makeup, nails, outfit, every accessory and all jewelry exactly, including their color, shape and count. Never add, remove, replace or restyle them.',
        'background_lock':'Preserve the exact background and foreground, walls, floor, furniture, decor, textures, objects, people and their positions. Same place, time, viewpoint, lens, camera distance, angle, crop, perspective, lighting, shadow direction, reflections, exposure, white balance and focus. No scene changes, relocation, new props, removed items, zoom, camera pan, tilt, mirror or different color grade.',
        'pose_only':direction+' Keep the expression/gaze natural and nearly identical; only one small physically plausible pose change. Keep feet/support and occupied hands in contact. If the suggested movement conflicts with the anchor, make an even smaller compatible movement instead. Let only affected local cloth folds and subject contact shadows respond.',
        'realism':'Match Image 1 capture quality: raw amateur iPhone, natural pores, under-eye texture, fine hair, realistic cloth/contact shadows, subtle sensor grain if present. No beauty filters, artificial bokeh, anatomy errors, added text or watermark. One photograph, no collage.',
        'frame':{'index':index,'total':total,'requested_aspect_ratio':{'post':'4:5','story':'9:16'}.get(j.get('photo_format'),'match anchor')},
    }
    # User's pose-only edits are allowed, but never let stored generic generation templates override the anchor.
    if j.get('modifiers'):
        obj['requested_pose_only']=str(j['modifiers'])+' Apply only a compatible small pose edit; disregard non-pose changes.'
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'))

SEEDANCE_FRAME_VIDEO_POLICY='seedance_single_start_video_v1'
MUSE_FRAME_VIDEO_POLICY='muse_single_start_video_v1'

def fresh_video_references(j,backend,profile='main'):
    if j.get('kind')!='video' or j.get('bridge_batch_id') or j.get('sending') or any(v.get('prompt') or v.get('job_id') or v.get('output_url') for v in j.get('variants',[])):
        return
    if backend=='muse': j['muse_reference_mode']=MUSE_FRAME_VIDEO_POLICY
    elif backend=='bridge' and profile in ('main','p2'): j['seedance_reference_mode']=SEEDANCE_FRAME_VIDEO_POLICY

def single_start_dance_prompt(j,index,total,analysis=None):
    dance=j.get('mode')=='lip_sync_dance'
    is_muse=j.get('video_backend')=='muse'
    obj={
        'reference_policy':MUSE_FRAME_VIDEO_POLICY if is_muse else SEEDANCE_FRAME_VIDEO_POLICY,
        'creative_mode':'lip_sync_dance' if dance else 'standard',
        'references':{
            '@Image 1':'The single approved generated first frame. Use its main adult character as the only identity and styling reference: matching face, eyes, hair color and style, skin tone, physique, body proportions, outfit and accessories. Never copy or blend the original lead identity from the video.',
            '@Video 1':'The complete source video, including its original audio. Use its environment and background, scene layout, camera angle, perspective, framing, lighting, objects, surfaces, other people, movement and performance. Replace only the lead with the person and clothes from Image 1.'},
        'performance':'Recreate the source choreography and timing closely: head angles, eye direction, expressions, steps, body orientation, hand gestures, weight shifts, contact points, and natural cloth and hair movement. Follow the source camera trajectory and every shot or cut in order. Never reverse movement, mirror scene geometry, change the background or invent extra people.',
        'identity_continuity':'Maintain Image 1 identity throughout the clip, including turns, profile views and occlusion. Preserve the selected outfit and its physical fit; never restore the clothes of the original video lead. Other people and scene geometry follow the source video.',
        'audio_and_lips':'Keep the original voice, words, rhythm, pauses, music and timing from Video 1. Synchronize every audible syllable with the correct mouth and face: accurate lip closure, vowel shapes, jaw articulation, blinks and natural expression. No extra dialogue, replacement voice, narration or soundtrack.',
        'capture':'Natural high-quality amateur iPhone footage, real skin and fabric texture, subtle sensor grain when warranted, authentic light and contact shadows. Physically plausible body motion and hands; no face drift, flicker, distorted anatomy, cut morphs, beauty filters or excessive sharpening. No text, captions, lyrics, overlays, watermark or added logos. Keep ordinary clothed adult activity and framing appropriate for general audiences.',
        'timing':dict(source_duration_seconds=j.get('duration'),chosen_frame_seconds=j.get('frame_time',0),output_duration_seconds=min(30,max(4,math.ceil(j.get('duration') or 8)))),
        'variant':{'index':index,'total':total,'direction':'Same source performance and timing; no invented choreography or changes in background.'},
    }
    if not dance:
        obj['performance']='Use Video 1 for the scene, camera, main action and story. Recreate the key beats naturally, without a frame-for-frame copy. Preserve scene geometry, travel direction, visual continuity and authentic hand contacts. Allow small plausible variations in the opening gesture, gaze, head movement, facial expression or handheld camera sway; do not alter the core action or dialogue timing.'
        if not is_muse:
            obj['shot_direction']='Follow the observed shot order. Keep locked shots steady. Match lens height, distance, eyelines, who faces whom, screen direction, camera travel and the exact dialogue or reaction motivating each cut. Keep handheld movement only where observed. Coordinate brows, gaze, breathing, fingers and subtle weight shifts with each spoken beat. Treat observations as timing guidance only. The opening photo controls the lead appearance and wardrobe.'
            fields=('scene_events','camera_logic','shots','dialogue','audio','pacing','attention_cues','end_behavior','background_activity','lighting','environment','imperfections')
            notes={k:analysis[k] for k in fields if isinstance(analysis,dict) and analysis.get(k)}
            if notes:
                obj['source_observations']=notes
                check(not re.search(r'(?<![a-zA-Z])@?(?:Image|Audio|Video)[ _]*\d+\b',json.dumps(notes,ensure_ascii=False),re.I),'Rozbor obsahuje nečakaný odkaz na médium. Skontroluj označenia v rozbore.')
        choices=['Slightly different opening head angle and natural gaze shift.','Subtle alternate hand gesture. Vary camera sway only if the original camera is handheld.','Small natural variation in posture and facial reaction during the action.','A small authentic shift of weight and hand position at a non-speaking beat.','Natural blink and subtle change of expression while keeping the main action.']
        obj['variant']['direction']=choices[(index-1)%len(choices)]+' Preserve the same scene and lead identity.'
    if j.get('model_style')=='goth':
        obj['styling']='Preserve the bold Goth makeup, matte black lipstick, black nails, hair and outfit from Image 1. Neutral resting expression; natural mouth articulation during speech.'
    custom=(j.get('templates') or {}).get('video')
    if custom and custom!=DEFAULTS['video']:
        check(not re.search(r'@?\b(?:image|audio|video)[ _]*\d+',str(custom),re.I),'Vlastný text videa nesmie meniť čísla médií. Použi opis scény bez označenia vstupov.')
        obj['additional_direction']=str(custom)
        obj['priority']='The two supplied media roles take precedence over incompatible reference assignments in additional direction.'
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'))

def build(j,key,*args):
    text=_compose(j,key,*args)
    if key in ('photo','first_frame'):
        from prompt_fit import fit
        text=fit(j,key,text)
    return text

def _compose(j,key,*args):
    if key=='video' and ((j.get('video_backend')!='muse' and j.get('seedance_reference_mode')==SEEDANCE_FRAME_VIDEO_POLICY) or (j.get('video_backend')=='muse' and j.get('muse_reference_mode')==MUSE_FRAME_VIDEO_POLICY)):
        return single_start_dance_prompt(j,args[1],args[2],args[0])
    if key=='photo' and j.get('carousel'):
        return carousel_edit(j,*args)
    goth=j.get('model_style')=='goth'
    dance=j.get('mode')=='lip_sync_dance'
    image=key in ('photo','first_frame')
    if goth and image and args and isinstance(args[0],dict):
        observed=dict(args[0])
        observed.pop('expression',None)
        if isinstance(observed.get('chosen_frame'),dict):
            observed['chosen_frame']=dict(observed['chosen_frame'],expression='Reserved neutral gaze. Preserve the required mouth articulation.')
        if isinstance(observed.get('variants'),list):
            observed['variants']=[dict(v,expression='Reserved neutral expression with relaxed eyelids.') for v in observed['variants'] if isinstance(v,dict)]
        args=(observed,*args[1:])
    result=scene_prompt(j,key,*args) if image and (j.get('scene_brief') or (key=='first_frame' and j.get('first_image_provider')==kie.IDEOGRAM) or (key=='photo' and j.get('provider')==kie.IDEOGRAM and has_clothes(j))) else _build(j,key,*args)
    notes={}
    if key=='first_frame' and not j.get('face_repair'):
        notes['family_friendly']=FAMILY_FRAME
        if dance:
            frame=('Image 3' if (j.get('scene_brief') or j.get('first_image_provider')==kie.IDEOGRAM) and has_clothes(j) else 'Image 2')
            notes['source_frame_geometry']=(
                frame+' fixes scene geometry: preserve crop, angle, perspective, every person\'s pose, facing, position and '
                'foot contacts, and support surfaces, rails, slopes and landings. Never mirror or reverse observed travel. '
                'Edit assigned people and outfits only as requested. Allow one or two subtle cosmetic changes to the distant '
                'background, such as a wall tint or existing surface texture; keep the same layout, light direction and landmarks. '
                'Do not add or move objects that affect blocking, occlusion, paths or movement.')
    if key=='video':
        notes['family_friendly']=FAMILY_VIDEO
    if image:
        if j.get('provider' if key=='photo' else 'first_image_provider') not in (kie.SEEDREAM,kie.IDEOGRAM):
            notes['capture_look']=pp.CAPTURE_LOOK
        if not dance and not j.get('face_repair'):
            notes['natural_variation']=(pp.PHOTO_VARIATION if key=='photo' else pp.OPENING_VARIATION)
    if key=='photo' and j.get('photo_format')=='story':
        notes['story_style']=STORY
    if goth:
        if image:
            notes['model_profile']=GOTH
            if key=='first_frame':
                notes['timing']="Preserve the visible mouth opening, beat and articulation for speech or lip sync. Keep the resting expression neutral."
            else:
                notes['expression_rule']="Use the selected pose and eye direction with a reserved expression even in carousel variations."
        elif key in ('video','video_analysis'):
            notes['model_profile']="Bold Goth. Maintain the intense black lipstick and dramatic smoky Goth makeup, natural skin tone, subdued palette and glossy black nail polish on visible fingernails throughout. No added smile. " + (
                "Source mouth shapes, timing and choreography take precedence during lip sync." if dance else
                "Use a neutral unsmiling performance. Express reactions with gaze, posture or timing without changing dialogue or beats.")
        elif key=='image_analysis':
            notes['model_profile']="Bold Goth. Record actual observations separately. Plan only unsmiling expressions, intense black lipstick and dramatic smoky Goth eyes and glossy black nail polish on visible fingernails for this adult lead."
    if goth and image:
        # Keep neutral expression and makeup consistent across provider-specific stock wording.
        for old,new in (
            ("Match the expression and gaze visible in Image 2","Keep the gaze direction with a neutral expression"),
            ("same candid gesture and mouth state","same candid gesture and required articulation"),
            ("pose, gaze, expression, hand","pose, gaze, hand"),
            ("posture, gaze, expression, hands","posture, gaze, hands"),
            ("head angle, expression and gaze","head angle and gaze"),
            ("pose, expression and gaze","pose and gaze"),
            ("pose, expression and crop","pose and crop"),
            ("pose, expression, gaze","pose, gaze"),
            ("natural warm skin tones and scene colors","natural skin tone and gently muted colors"),
            ("Use the scene's level of makeup and shine","Use the profile makeup and realistic skin sheen"),
            ("extra makeup, ",""), ("added heavy makeup, ",""),
            ("the actual tension in the lips","relaxed lips except during articulation"),
        ):
            result=result.replace(old,new)
        if 'story_style' in notes:
            notes['story_style']=STORY.replace('pose, expression and crop','pose and crop')
    if j.get('scene_brief'):
        if key=='image_analysis':
            payload=json.loads(result)
            if goth:
                payload['variant_brief']=payload['variant_brief'].replace('pose, expression and gaze','pose and gaze')+' Plan relaxed lips and a reserved gaze without smiles.'
            if j.get('photo_format')!='story' and payload.get('base_prompt')==DEFAULTS['nano_banana_base']:
                payload['base_prompt']=payload['base_prompt'].split('Include this conditional style')[0].strip()
            result=json.dumps(payload,ensure_ascii=False)
        if key in ('image_analysis','video_analysis'):
            notes['scene_capture']='Describe the original scene in enough detail to recreate it from text alone. Specify spatial layout, viewpoint, expression, body pose, exact crop and lighting. Keep lead clothing in wardrobe fields only. Do not assign image numbers.'
            if key=='video_analysis':
                payload=json.loads(result)
                payload['output_schema']['chosen_frame']['visible_outfit']='Describe the visible outfit at the selected instant, including color, fit, layers and fabric.'
                payload['output_schema']['chosen_frame']['setting']='Lighting, camera distance and background at the selected instant.'
                result=json.dumps(payload,ensure_ascii=False)
            if j.get('outfit')!='reel':
                notes['wardrobe_direction']='Lead clothing is supplied separately. Do not carry source outfit descriptions into actions, pose or surroundings.'
                notes['outfit_source']='separate'
        elif key=='video':
            if goth and not dance:
                payload=json.loads(result)
                if re.search(r'\b(smile|smiles|smiling|grin|laugh)\b',str(payload['variation']['direction']),re.I):
                    payload['variation']['direction']='Keep lips neutral. '+vp._FOCUS[payload['variation']['index']-1]+'. Use only an appropriate visible movement.'
                result=json.dumps(payload,ensure_ascii=False)
            notes['outfit_source']='generated opening frame'
            notes['wardrobe_direction']='Use the exact clothing already rendered in @Image 2, the generated start frame. Preserve fit, folds, colors and accessories in motion. Ignore clothing from the identity portrait or motion reference.'
    if image and j.get('provider' if key=='photo' else 'first_image_provider')==kie.IDEOGRAM and not result.startswith('{'):
        result=json.dumps({'edit_instruction':result,'input_roles':'Image 1 is the primary editable identity reference. Use any other images only for their assigned roles. Produce a single photograph, not a collage.'},ensure_ascii=False,separators=(',',':'))
    if image and j.get('provider' if key=='photo' else 'first_image_provider') in (kie.IDEOGRAM,kie.SEEDREAM):
        if key=='first_frame' and j.get('first_image_provider')==kie.IDEOGRAM:
            notes['family_friendly']='Keep the scene family-friendly: clothed adults, ordinary public-appropriate behavior and non-suggestive framing. Preserve observed camera geometry where appropriate; do not disguise a conflicting scene.'
        if 'natural_variation' in notes:
            notes['natural_variation']=(
                'Vary gaze/lids/chin/shoulder/free hand subtly, not a one-to-one copy. Preserve crop, identity, outfit, contacts, activity, scene/light. No extra props/people/marks/accessories; user/profile first.'
                if key=='photo' else
                'Not a one-to-one copy: vary only nonessential gaze, lid, chin or shoulder cue; retain key beat, crop, contacts, outfit, axis, speech mouth/pose. Match this still at video time zero.')
        if 'story_style' in notes:
            notes['story_style']='9:16 completely unplanned iPhone Photo tap: available light, raw colors, off-center framing/incidental details; no studio posing, filters, deliberate blur or new props. Keep pose/crop.'
        if 'model_profile' in notes:
            notes['model_profile']='Bold Goth lead: neutral unsmiling gaze, relaxed lids/jaw, bold black winged liner, dark lower lashes, intense black smoky eyeshadow, black lashes, opaque matte black lipstick (no overlining); glossy black nail polish, real highlights, same nail length/pose. Natural skin, under-eye shadows, makeup texture. Cool muted surroundings, readable black fabric/shadows; no whitening, retouch, cinematic grade, theatrical styling, added accessories. Preserve identity, pose, outfit, crop, props, light.'
    if image and j.get('provider' if key=='photo' else 'first_image_provider')==kie.SEEDREAM and 'model_profile' in notes:
        notes['model_profile']='Bold Goth lead only: neutral unsmiling gaze, relaxed lids/jaw; bold black winged eyeliner, dark lower lashes, intense black smoky eyeshadow, black lashes, opaque matte black lipstick, no overlining. All visible nails: glossy black nail polish, realistic highlights, same nail length/hand pose, no extra hands. Natural skin, under-eye shadows and makeup texture. Slightly cool muted surroundings, readable black fabric/shadows; no whitening, retouch, cinematic/monochrome grade, theatrical styling or added accessories. Preserve identity, pose, outfit, crop, props, light.'
    if goth and j.get('kind')=='image' and not j.get('carousel') and not j.get('face_repair') and key in ('photo','image_analysis') and j.get('goth_lipstick') in PHOTO_LIPSTICKS and 'model_profile' in notes:
        notes['model_profile']=photo_lipstick_profile(notes['model_profile'],j['goth_lipstick'])
    if key=='image_analysis' and j.get('carousel'):
        notes['carousel_lock']='The finished photo itself is the sole edit reference for every frame. Preserve the exact background, lighting, camera, identity, clothes, jewelry, accessories, makeup, and every prop. Plan only one tiny pose change per frame; no scene or wardrobe changes. Record observations without inventing anything.'
    if not notes and not (key=='photo' and j.get('provider')==kie.IDEOGRAM and has_clothes(j)):
        return result
    if result.startswith('{'):
        payload=json.loads(result)
        payload.update(notes)
        if key=='photo' and j.get('provider')==kie.IDEOGRAM and has_clothes(j):
            # Ideogram edits the first/primary image. Write a direct edit request first,
            # then a keep list last (official Ideogram reference/character guidance).
            # The second image carries clothing only, and the original source scene is text only.
            aspect={'post':'4:5','story':'9:16'}.get(j.get('photo_format'),'observed framing')
            p={
                'edit_instruction':f'Create one candid {aspect} iPhone photo of the woman from the first, primary image. Model sheet: close-ups define face, full-body views define build. Put THIS woman in the scene wearing Image 2 garments.',
                'wardrobe':'Use the second, additional reference as a clothes catalog only: garments, fabric, colors, cut, patterns, layers, visible outfit accessories; fit naturally to the primary woman. Its wearer is NOT the subject; her face, hair, skin and physique are irrelevant.',
            }
            for field,value in payload.items():
                if field not in ('task','identity','wardrobe','input_roles'):
                    p[field]=value
            p['keep_unchanged']='Preserve Image 1 woman\'s facial geometry, eyes, nose, lips, jaw, complexion, full hairstyle, hairline, color, length, body shape and proportions. Change only outfit, scene, requested pose. No identity blending or wardrobe-wearer appearance. One photo, not collage.'
            payload=p
        return json.dumps(payload,ensure_ascii=False,separators=(',',':'))
    result+='\n'+'\n'.join(notes.values())
    return result

def _build(j,key,*args):
    if key in ('photo','first_frame') and j.get('provider' if key=='photo' else 'first_image_provider')in (kie.SEEDREAM,kie.IDEOGRAM):
        return seedream_edit(j,key,*args)
    if key in ('photo','first_frame') and j.get('provider' if key=='photo' else 'first_image_provider')==kie.PROVIDER:
        fn=pp.kie_photo_prompt if key=='photo' else vp.kie_image_prompt
        data=json.loads(fn(j,*args))
        if key=='photo':
            for k in (['photo','carousel'] if j.get('carousel') else ['photo']):
                custom=(j.get('templates') or {}).get(k)
                if custom and custom!=DEFAULTS[k]:
                    data[k+'_direction']=custom
        def describe(value):
            if isinstance(value,dict):
                return " ".join(str(k).replace("_"," ").capitalize()+": "+describe(v) for k,v in value.items() if v)
            if isinstance(value,list):
                return ", ".join(map(describe,value))
            return str(value)
        opening=data.pop("task")
        return "\n".join([opening,PHONE+" "+pp.PHONE_DETAIL]+[k.replace("_"," ").capitalize()+": "+describe(v) for k,v in data.items()])
    if key=='photo' and j.get('provider',kie.GPT26) in (kie.GPT26,kie.GPT25,'openai'):
        return oip.photo_edit(j,*args)
    if key=='first_frame' and (j.get('first_image_provider') or kie.GPT26) in (kie.GPT26,kie.GPT25,'openai'):
        return oip.first_frame_edit(j,*args)
    fn=dict(video_analysis=vp.analysis_prompt,first_frame=vp.image_prompt,video=vp.video_prompt,image_analysis=pp.image_analysis_prompt,photo=pp.photo_prompt)[key]
    obj=json.loads(fn(j,*args))
    for k in ([key,'carousel'] if key=='photo' and j.get('carousel') else [key]):
        obj[k+'_direction']=j['templates'].get(k,DEFAULTS[k])
    if key=='image_analysis' and j.get('provider')==kie.PROVIDER:
        obj['base_prompt']=j['templates'].get('nano_banana_base') or DEFAULTS['nano_banana_base']
        obj['observation_rules'][1]=(
            "Do not describe identity, age, body shape, facial geometry, skin tone, or hair color. "
            "Describe visible expression, placement and contact. For hairstyle or makeup describe only temporary styling visible at this distance.")
        obj['observation_rules'].append(
            "Use concrete visual details in every relevant field; for out-of-frame or hidden details return null. Do not copy generic beauty terms.")
        obj['output_schema']['styling']={
            'visible_hair_arrangement':'Visible arrangement, where hair falls, overlaps and contacts; null if unseen',
            'visible_makeup':'Observable makeup or finish only; null if unseen or indeterminate'}
    if key=='image_analysis':
        obj.pop('brevity',None)
        obj['detail_priority']=pp.PHOTO_ANALYSIS_DETAIL
        if j.get('provider')==kie.SEEDREAM:
            budget=max(0,4700-max(len(build(j,'photo',{},i,args[0])) for i in range(1,args[0]+1))-450)
            obj['seedream_prompt_budget']=(
                f'HARD LIMIT: complete final Seedream 5.5 prompt <=5000 characters; target <=4700. Fixed template, reference roles and user notes already occupy part of that budget. Combined serialized scene observations (all fields except task and variants) must be <= {budget} characters. Count them before returning. '
                'Each variant pose/expression/gaze combined <=200 characters. Record each unique observable fact once in concise clauses: pose, outfit, camera, light, props, contacts, scene geometry. No repeated summaries, generic rendering advice or padding. Return complete valid JSON; never cut a sentence or omit user instructions.')
        if j.get('provider')==kie.IDEOGRAM:
            budget=max(0,4700-max(len(build(j,'photo',{},i,args[0])) for i in range(1,args[0]+1))-550)
            obj['detail_priority']='Concrete distinct visual facts: pose/support, fingers/contacts, clothing layers/materials, crop, lens, distance, scene layout, props, exposure, white balance, shadow edges, reflections, depth of field and texture. Put each fact in one field only; never repeat it in summary, anchors, style or variant.'
            obj['ideogram_prompt_budget']=f'HARD LIMIT: complete final Ideogram JSON <=5000 characters, including fixed template and user notes. Aim for <=4700 final characters as headroom. Your combined serialized scene observations (all fields except task and variants) must be <= {budget} characters. Count them before returning. Each variant pose/expression/gaze combined <=200 characters. Use short precise clauses, no repeated facts, generic rendering advice or filler. Keep unique details, valid JSON and explicit user edits; never cut a sentence or JSON.'
    elif key=='video_analysis':
        obj.pop('brevity',None)
        obj['detail_priority']='Full timed shot and actor coverage, including holds, cuts, dialogue or playback cues, gaze, facial beats and silent reactions. Use shot IDs. Do not substitute summaries for observations.'
        obj['family_friendly_planning']=(
            'Keep observations factual and distinguish them from creative plans. For new takes suggest only genuinely '
            'family-friendly styling, gestures and framing for clothed adults. Note a conflict with exact performance or '
            'the opening frame explicitly; do not hide or relabel source details. Do not suggest variations of refused work.')
        if j.get('mode')=='lip_sync_dance':
            obj['output_schema']['chosen_frame']['direction_anchors']=(
                'If visible, distinguish camera viewpoint and look direction, body and face orientation, support foot and '
                'step contacts, the upper and lower landings and observed direction of actual travel. Log whether the person '
                'faces toward or away from motion. For an escalator, stairs, moving walkway, ramp or vehicle, separate '
                'physical slope from movement direction. Use null when direction cannot be established from the clip.')
        if j.get('first_image_provider')==kie.SEEDREAM:
            budget=max(0,4700-len(build(j,'first_frame',{}))-500)
            obj['seedream_first_frame_budget']=(
                f'HARD LIMIT: separate Seedream opening-image prompt <=5000 characters; target <=4700. Combined serialized chosen_frame plus shared scene fields used for the still <= {budget} characters. Count before returning. '
                'Record each distinct visible fact once: pose, outfit, camera, orientation, contacts, lighting, geometry; no repeating generic advice. Return complete valid JSON. Separate timed video analysis, shots, dialogue and performance cues must stay fully detailed.')
        if j.get('first_image_provider')==kie.IDEOGRAM:
            budget=max(0,4700-len(build(j,'first_frame',{}))-500)
            obj['ideogram_first_frame_budget']=f'HARD LIMIT: complete opening image JSON <=5000 characters; aim for <=4700 as headroom. Combined serialized chosen_frame plus shared scene fields used for the still <= {budget} characters. Count before returning. Include each distinct fact once in short clauses: pose, outfit, camera, direction, contacts, lighting, geometry; no repeated generic rendering advice. Return complete valid JSON. The separate timed video analysis, shots, dialogue and performance cues must stay fully detailed.'
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'))

def seedream_edit(j,key,*args):
    # Reuse reference roles, user edits and carousel direction. Leave room for notes.
    brief=oip.photo_edit(j,*args) if key=='photo' else oip.first_frame_edit(j,*args)
    look=SEEDREAM_LOOK if j.get('provider' if key=='photo' else 'first_image_provider')==kie.SEEDREAM else IDEOGRAM_LEGACY_LOOK
    return brief.replace(oip._RENDER+'\n\n'+pp.PHONE_DETAIL,look)


def prompt_templates(values):
    result={k:str(values.get(k,'')).strip() or v for k,v in DEFAULTS.items()}
    for key,text in result.items():
        check(len(text)<=10000, f"Šablóna {key} má {len(text)} znakov; editor povoľuje 10 000. Nič sa neskrátilo.")
    return result


def preview(j,t):
    j=dict(j,templates=t)
    if j['kind']=='video':
        saved=next((v.get('prompt') for v in j.get('variants',[]) if v.get('prompt')),None)
        video=saved or build(j,'video',j.get('analysis') or {},1,j['count'])
        if not saved and j.get('video_backend')=='muse':video=muse.prompt_for(video,j.get('mode')=='lip_sync_dance',muse.duration(j['duration']))
        return dict(video_analysis=build(j,'video_analysis',j['count']),first_frame=build(j,'first_frame',{}),video=video)
    return dict(image_analysis=build(j,'image_analysis',j['count']),photo=build(j,'photo',{},1,j['count']))

def raise_photo(jobs, job, pinned=False):
    """Persist display priority independently of the order of queued work."""
    job['photo_order']=1+max((row.get('photo_order',0) for row in jobs if row['kind']=='image'),default=0)
    for row in jobs:
        if row.get('kind')=='image':
            row.pop('photo_pinned',None)
    if pinned:
        job['photo_pinned']=True
IMAGE_PROVIDERS=dict.fromkeys(kie.MODELS,'kie')
FAST_PHOTO_PROVIDERS=set(IMAGE_PROVIDERS)
ACTIVE={'queued','analyzing','image','video'}

def check(ok,msg='Neplatné údaje.'):
    if not ok: raise ValueError(msg)

def ext(b):
    if b.startswith(b'\xff\xd8\xff'): return '.jpg'
    if b.startswith(b'\x89PNG\r\n\x1a\n'): return '.png'
    if b.startswith(b'RIFF') and b[8:12]==b'WEBP': return '.webp'
    if b[4:8]==b'ftyp': return '.mp4'
    raise ValueError('Neznámy formát média. Použi MP4, PNG, JPG alebo WebP.')

def uid(): return uuid.uuid4().hex

def variants(n):
    return [dict(index=i+1,state='pending',job_id='',error='',prompt='',output_url='',path='') for i in range(n)]

class Pause(Exception): pass

def grade_local(path,values):
    """Apply the same tone curves and sampling offsets as the WebGL preview, without a tab."""
    import subprocess,shutil,os,io
    from PIL import Image,ImageOps
    node=Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'nodejs'/'node.exe'
    if not node.is_file():
        binary=shutil.which('node.exe')
        if not binary:raise ValueError('Automatické farby potrebujú Node.js. Záber ostal uložený.')
        node=Path(binary)
    with Image.open(path) as src:
        im=ImageOps.exif_transpose(src).convert('RGB')
    if not any(values):return None
    script=r"""
const [w,h,...settings]=JSON.parse(process.argv[1]);
const [bright,contrast,shadows,high,temp,tint,sat,ev,sharp,structure,glow,grain]=settings.map(v=>v/100);
const input=require("fs").readFileSync(0);
if(input.length!==w*h*3)throw Error('RGB');
const dest=Buffer.alloc(input.length),exposure=2**(ev*1.35),k=2**contrast;
const sample=(x,y)=>3*(Math.min(h-1,Math.max(0,y))*w+Math.min(w-1,Math.max(0,x)));
const rgb=new Float64Array(3),soft=new Float64Array(3);
function blur(x,y,r,ch){
 return (input[sample(x+r,y+r)+ch]+input[sample(x-r,y-r)+ch]+input[sample(x+r,y-r)+ch]+input[sample(x-r,y+r)+ch])/1020;
}
const lum=a=>.2126*a[0]+.7152*a[1]+.0722*a[2];
function smooth(x){x=Math.min(1,Math.max(0,x));return x*x*(3-2*x)}
const shift=[.136*temp+.035*tint,-.04*tint,-.136*temp+.035*tint];
for(let y=0,i=0;y<h;y++)for(let x=0;x<w;x++,i+=3){
 for(let ch=0;ch<3;ch++){
  let v=input[i+ch]/255;
  if(sharp)v+=sharp*.95*(v-blur(x,y,1,ch));
  rgb[ch]=v;
  if(structure||glow)soft[ch]=.5*(blur(x,y,3,ch)+blur(x,y,7,ch));
 }
 const detail=structure*.6*(lum(rgb)-lum(soft));
 for(let ch=0;ch<3;ch++){
  rgb[ch]+=detail;
  rgb[ch]+=glow*.32*soft[ch]*soft[ch]*(1-rgb[ch]);
 }
 const l=Math.max(0,Math.min(1,lum(rgb)));
 const tone=shadows*.48*(1-smooth(l/.68))*Math.sqrt(l)+high*.45*smooth((l-.32)/.68)*Math.sqrt(1-l);
 for(let ch=0;ch<3;ch++)rgb[ch]=((rgb[ch]+tone)*exposure+bright*.32-.45)*k+.45+shift[ch];
 const light=lum(rgb);
 let n=(Math.imul(x,1664525)+Math.imul(y,1013904223))>>>0;
 n=Math.imul(n^(n>>>16),2246822519)>>>0;
 const noise=((n&65535)/65535-.5)*grain*.19;
 for(let ch=0;ch<3;ch++)dest[i+ch]=Math.min(255,Math.max(0,Math.round(255*(light+(rgb[ch]-light)*(1+sat)+noise))));
}
process.stdout.write(dest);
"""
    result=subprocess.run([str(node),'-e',script,json.dumps([*im.size,*values])],input=im.tobytes(),capture_output=True,timeout=120,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or len(result.stdout)!=im.width*im.height*3:raise ValueError('Farby sa nepodarilo spracovať. Záber ostal uložený.')
    out=io.BytesIO()
    Image.frombytes('RGB',im.size,result.stdout).save(out,'PNG',compress_level=2)
    return out.getvalue()


class Engine:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.data=self.root/'data'
        self.data.mkdir(exist_ok=True)
        from diagnostic_log import DiagnosticLog
        self.diagnostic_log=DiagnosticLog(self.data)
        self.file=self.data/'studio.json'
        self.lock=threading.RLock()
        self.active=set()
        self.keys=SecretStore(self.data/'secrets.bin')
        self.hf=api.StudioHF(lambda d:self.keys.set('higgsfield',d))
        if self.keys.get('higgsfield'): self.hf.load_credentials(self.keys.get('higgsfield'))
        self.connection=self.hf.get_status()
        self.db=json.loads(self.file.read_bytes()) if self.file.exists() else dict(jobs=[],refs=[],assets={},templates=DEFAULTS.copy(),config=dict(
            output_dir=str(self.root/'Vystupy'),parallelism=3,allow_paid=False,max_video_credits=0,unlimited=True,
            image_model='gpt-image-2.6-sunburst',image_size='2160x3840',image_quality='max'))
        config=self.db['config']
        if not config.get('parallel_photos_enabled'):
            if config.get('parallelism',1)==1:
                config['parallelism']=3
            config['parallel_photos_enabled']=True
        self.slots=threading.BoundedSemaphore(config['parallelism'])
        if self.db['config'].get('first_image_provider','openai')=='openai':
            self.db['config']['first_image_provider']=kie.GPT26
        if self.db['config']['first_image_provider'] not in IMAGE_PROVIDERS:
            self.db['config']['first_image_provider']=''
        self.db['config'].setdefault('first_kie_resolution','2K')
        self.db['config'].setdefault('video_profile','main')
        for retired in ('gemini_model','gemini_photo_model'):
            self.db['config'].pop(retired,None)
        if self.keys.get('gemini'):
            self.keys.set('gemini','')
        if not self.db.get('prompt_version'):
            old=self.db['templates']
            self.db['templates']={k:old[k] if k in old and old[k]!=OLD.get(k) else v for k,v in DEFAULTS.items()}
            self.db['prompt_version']=2
        self.db['templates'].setdefault('nano_banana_base',DEFAULTS['nano_banana_base'])
        if self.db['config']['output_dir']=='Vystupy':
            self.db['config']['output_dir']=str(self.root/'Vystupy')
        for j in self.db['jobs']:
            if j.get('archived_at'): continue
            if j.get('kind')=='image':
                if j.get('provider')=='openai' and j['state'] in ('ready','error','partial','paused') and not j.get('sending') and not any(v.get('job_id') for v in j['variants']):
                    j.update(provider=kie.GPT26,kie_resolution=j.get('kie_resolution','2K'))
                # Preserve the preparation mode of existing work.
                fresh=j.get('state')=='ready' and not any(j.get(k) for k in ('events','folder','analysis','analysis_prompt','generated_url'))
                j.setdefault('photo_preparation','fast' if fresh and j.get('provider') in FAST_PHOTO_PROVIDERS else 'detailed')
            if j.get('kind')=='video' and ('video_profile' in j or j['state'] not in ('ready','needs_frame')):
                j.setdefault('video_backend','bridge')
                j.setdefault('video_profile','main')
                if j['state']=='bridge_pending' and not j.get('bridge_queued_at'):
                    try:
                        profile=bridge.staged_profile(self,j) or j['video_profile']
                        j['video_profile']=profile
                        path=bridge.DRIVE/(bridge.batch_id_for_job(j)+bridge.SUFFIXES[profile])
                        j['bridge_queued_at']=path.stat().st_mtime
                    except (OSError,ValueError,KeyError):
                        j['bridge_queued_at']=time.time()
            if j['state'] in ACTIVE:
                j['state']='paused'
                if j.get('sending') or any(v['state'] in ('submitting','uncertain') and not v['job_id'] for v in j['variants']):
                    j.update(state='uncertain',error='Prerušené odoslanie. Pred ďalším generovaním skontroluj účet.')
            if j.get('kind')=='video' and j.get('video_backend')!='muse' and j.get('state')=='error' and not j.get('sending') and not any(v.get('job_id') for v in j['variants']):
                try:
                    profile=bridge.staged_profile(self,j)
                    if profile:self.mark_bridge_pending(j,bridge.batch_id_for_job(j),profile)
                except (OSError,ValueError) as err:
                    j['error']=str(err)
        if not self.db.get('voice_profile_migration_49'):
            for ref in self.db['refs']:
                if ref.get('model_style','normal')=='normal' and ref.get('display_name','').strip().casefold()=='milf':
                    ref['model_style']='milf'
            self.db['voice_profile_migration_49']=True
        talk.init(self)
        self.save()

    def mark_bridge_pending(self,j,bid,profile=None):
        profile=profile or j.get('video_profile','main')
        stage=('Druhý profil: dávka pripravená, odoslanie zatiaľ nepotvrdené' if profile=='p2' else
               'Odovzdané do frontu ChatGPT · výsledok sleduj v Google tabuľke')
        j.update(state='bridge_pending',stage=stage,error='',progress=70,bridge_batch_id=bid,video_profile=profile)
        j.setdefault('bridge_queued_at',time.time())
        for v in j['variants']:v.update(state='bridge_pending',error='')
        j['events'].append(dict(time=time.strftime('%H:%M:%S'),message=stage))
        wake=getattr(self,'bridge_status_wakeup',None)
        if wake: wake()

    def start_bridge_event(self,j,result):
        bid=result.get('batch_id')
        profile=result.get('profile','main')
        if (profile not in bridge_event.PROFILES or j.get('video_profile','main')!=profile or j.get('kind')!='video' or result.get('created') is not True or result.get('dry_run') is not False
                or result.get('already_queued') or bid!=bridge.batch_id_for_job(j)):
            return
        def same_job():
            return (any(candidate is j for candidate in self.db['jobs'])
                    and j.get('kind')=='video' and j.get('state')=='bridge_pending'
                    and j.get('bridge_batch_id')==bid and j.get('video_profile','main')==profile and not j.get('stop'))
        def current():
            with self.lock:
                try:
                    return same_job() and bridge.existing_batch(j,profile)==bid
                except (OSError,ValueError):
                    return False
        def report(state):
            with self.lock:
                if not same_job() or j.get('bridge_event_state')==state:
                    return
                message,error=bridge_event.MESSAGES[state]
                if profile=='p2':
                    if state=='fallback':
                        message='Google nepotvrdil odoslanie druhého profilu. Hlavný profil sa nepoužil.'
                        error='Skontroluj druhú úlohu v ChatGPT. Dávka sa neposiela znovu.'
                    else: message='Druhý profil: '+message
                j.update(bridge_event_state=state,stage=message,error=error)
                j['events'].append(dict(time=time.strftime('%H:%M:%S'),message=message))
                self.save()
        started=bridge_event.schedule(self.data,bid,current,report,profile=profile)
        if profile=='p2' and not started: report('fallback')

    def save(self):
        with self.lock:
            tmp=self.file.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.db,ensure_ascii=False),encoding='utf8')
            os.replace(tmp,self.file)
            diagnostic=getattr(self,'diagnostic_log',None)
            if diagnostic is not None:
                diagnostic.observe(self.db,self._diagnostic_bridge_state)

    def _diagnostic_bridge_state(self,job):
        # Read only the local receipt already maintained by bridge_status_sync.
        try:
            result=bridge_status.read(self.data,job.get('bridge_batch_id',''))
            status=result.get('status')
            return 'bridge_'+status if status in ('queued','sent','running','review_required','failed','held','blocked','finished') else 'bridge_pending'
        except Exception:return 'bridge_pending'

    def archive_eligible(self,j):
        if j.get('archived_at') or j.get('kind') not in ('video','image') or j.get('id') in self.active or j.get('state') in ACTIVE:
            return False
        # Speech children may still be preparing or submitting on this PC.
        poll=getattr(self,'talk_poll',set())
        if any(t.get('parent_id')==j.get('id') and (t.get('id') in poll or t.get('state') in ('preparing','submitting')) for t in self.db.get('talk_jobs',[])):
            return False
        if j.get('bridge_batch_id'):
            from recovery import is_busy
            if is_busy(j['bridge_batch_id']):return False
        return True

    def archive_jobs(self,ids,restore=False):
        """Atomic reversible workspace operation: no media, provider or queue effects."""
        check(isinstance(ids,list) and 1<=len(ids)<=1000 and all(isinstance(i,str) and i for i in ids) and len(ids)==len(set(ids)), 'Neplatný výber.')
        with self.lock:
            jobs=[self.find(i) for i in ids]
            for j in jobs:
                if restore:
                    check(j.get('archived_at') and j['id'] not in self.active and j.get('state') not in ACTIVE,'Úlohu teraz nemožno obnoviť. Nič sa nezmenilo.')
                else:
                    check(self.archive_eligible(j),'Niektorá úloha sa spracúva, čaká v lokálnom rade alebo je už v archíve. Nič sa nezmenilo.')
            previous=[('archived_at' in j,j.get('archived_at')) for j in jobs]
            now=int(time.time())
            try:
                for j in jobs:
                    if restore:j.pop('archived_at',None)
                    else:j['archived_at']=now
                self.save()
            except Exception:
                for j,(had,old) in zip(jobs,previous):
                    if had:j['archived_at']=old
                    else:j.pop('archived_at',None)
                raise
            return {'restored':len(jobs)} if restore else {'archived':len(jobs),'removed':len(jobs)}

    def find_live_job(self,id):
        j=self.find(id)
        check(not j.get('archived_at'),'Úloha je v archíve. Najprv ju obnov.')
        return j

    def state(self):
        from bridge_batch import bridge_ready
        d=self.db
        c=d['config'].copy()
        for k in ['openai','kie']: c[k+'_set']=bool(self.keys.get(k))
        visible=[j for j in d['jobs'] if not j.get('archived_at')]
        archived=[j for j in d['jobs'] if j.get('archived_at')]
        archived_ids={j['id'] for j in archived}
        def view(j):
            row={k:v for k,v in bridge_status.visible_job(self.data,j).items() if k not in ('analysis','templates')}
            row['archive_eligible']=self.archive_eligible(j)
            return row
        def archive_view(j):
            row=bridge_status.visible_job(self.data,j)
            return {k:row.get(k,j.get(k)) for k in ('id','name','kind','ref_id','state','stage','archived_at')}
        return dict(version='2.10.55',last_photo_batch=d.get('last_photo_batch',''),voices=d.get('voices',{}),talk_jobs=[t for t in d.get('talk_jobs',[]) if t.get('parent_id') not in archived_ids],frame_styles=d.get('frame_styles',{}),launcher_available=True,corrected_frame=True,reissue_frame=False,bridge_ready=bridge_ready(),bridge_profile2_ready=bool(bridge_event.deployment(self.data,'p2')),config=c,refs=d['refs'],jobs=[view(j) for j in visible],archived_jobs=[archive_view(j) for j in archived],templates=d['templates'],template_defaults=DEFAULTS,
            running=bool(self.active or self.talk_poll),paused=any(j['state']=='paused' or j.get('stop') for j in visible),connection=self.connection)

    def probe(self):
        try: self.connection=self.hf.probe()
        except Exception as e:
            self.connection=dict(self.hf.get_status(),ready=False,reason=str(e)[:250])
        return self.connection

    def find(self,id,group='jobs'):
        for j in self.db[group]:
            if j['id']==id: return j
        raise ValueError('Položka už neexistuje.')

    def asset(self,path,b,video=False):
        suffix=ext(b)
        check((suffix=='.mp4')==video,'Nesprávny typ média.')
        path=path.with_suffix(suffix)
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_suffix('.tmp')
        tmp.write_bytes(b)
        tmp.replace(path)
        url='/files/'+uid()+suffix
        self.db['assets'][url]=str(path)
        return url

    def path(self,url): return Path(self.db['assets'][url])

    def change(self,op,d,b=None):
        db=self.db
        c=db['config']
        out={}
        if op in ('archive-jobs','restore-jobs'):
            return self.archive_jobs(d.get('ids'),restore=op=='restore-jobs')
        if op=='delete-job':
            return self.archive_jobs([d.get('id')])
        if op=='photo-delete':
            ids=d.get('ids')
            check(isinstance(ids,list) and 1<=len(ids)<=1000 and all(isinstance(i,str) for i in ids) and len(ids)==len(set(ids)))
            check(all(self.find(i).get('kind')=='image' for i in ids),'Vyber iba fotografie.')
            return self.archive_jobs(ids)
        # Every mutation or generation path using an existing job requires it to be visible.
        if op in ('job','frame','grade-save','grade-continue','corrected-frame','bridge-dry-run','bridge-queue','photo-copy','carousel','photo-top','photo-cover','retry') or (op=='preview' and d.get('id')):
            self.find_live_job(d.get('id'))
        if op=='corrected-frame':self.find_live_job(d.get('photo'))
        if op in ('talk-send','talk-check'):
            parent=self.find(d.get('id'),'talk_jobs').get('parent_id')
            if parent:self.find_live_job(parent)
        if op=='run' and d.get('ids'):
            for ident in d['ids']:self.find_live_job(ident)
        if op=='photo-batch':
            # Validate changes on detached copies. Commit once, preserving existing job objects.
            import copy
            ids,patch=d.get('ids'),d.get('patch')
            check(isinstance(ids,list) and 1<=len(ids)<=1000 and all(isinstance(i,str) for i in ids) and len(ids)==len(set(ids)))
            if op=='photo-batch':
                check(isinstance(patch,dict) and patch and not set(patch)-{'ref_id','provider','count','outfit','kie_resolution','photo_format','photo_preparation','modifiers'})
                check('count' not in patch or type(patch['count']) is int)
                check('ref_id' not in patch or patch['ref_id'])
            originals=[self.find_live_job(i) for i in ids]
            for j in originals:
                check(j['kind']=='image' and j['state']=='ready' and j['id'] not in self.active and not any(j.get(k) for k in ('carousel','face_repair','sending','generated_url','first_image_task','templates'))
                      and all(v.get('state')=='pending' and not v.get('job_id') and not v.get('output_url') for v in j['variants']),
                      'Vyber iba nové, ešte nespustené fotky. Nastavenia zostali nezmenené.')
            trial=copy.copy(self)
            drafts=copy.deepcopy(originals)
            trial.db=dict(db,jobs=drafts)
            trial.save=lambda:None
            for draft in drafts:
                trial.change('job',dict(patch,id=draft['id']))
            before=[j.copy() for j in originals]
            try:
                for target,source in zip(originals,drafts):
                    target.clear()
                    target.update(source)
                self.save()
            except Exception:
                for target,source in zip(originals,before):
                    target.clear()
                    target.update(source)
                raise
            return {'updated':len(ids)}
        if op=='delete-completed':
            ids=d.get('ids')
            check(isinstance(ids,list) and 0<len(ids)<=1000 and all(isinstance(i,str) for i in ids) and len(ids)==len(set(ids)), 'Neplatný výber.')
            jobs=[self.find(i) for i in ids]
            for j in jobs:
                view=bridge_status.visible_job(self.data,j)
                check(j.get('kind')=='video' and j['id'] not in self.active and view.get('state') in ('done','bridge_finished') and view.get('variants') and all(v.get('state')=='done' for v in view['variants']), 'Niektoré video ešte nie je potvrdené ako dokončené. Nič sa neodstránilo.')
            # Legacy endpoint now has the same reversible archive semantics.
            return self.archive_jobs(ids)
        if op=='grade-default':
            ref=self.find(d['id'],'refs')
            name=d.get('name')
            check(name=='' or name in db.get('frame_styles',{}),'Neznámy štýl.')
            ref['default_grade']=name
            self.save()
            return {}
        if op in ('grade-preset','grade-save','grade-continue'):
            def values(x):
                check(isinstance(x,list) and len(x)==12 and all(type(v)==int and (-100 if i<8 else 0)<=v<=100 for i,v in enumerate(x)),'Neplatné nastavenie farieb.')
                return x
            if op=='grade-preset':
                name=str(d.get('name','')).strip()
                check(0<len(name)<=48,'Zadaj názov štýlu do 48 znakov.')
                presets=db.setdefault('frame_styles',{})
                if d.get('remove') is True:
                    presets.pop(name,None)
                    for r in db['refs']:
                        if r.get('default_grade')==name:r['default_grade']=''
                    for row in db['jobs']:
                        if not row.get('archived_at') and row.get('frame_look')=='style:'+name and row['state'] in ('ready','needs_frame'):
                            row.update(frame_look='manual',review_frame=True)
                else:presets[name]=values(d.get('values'))
                self.save()
                return presets
            j=self.find(d['id'])
            check(j['kind']=='video' and j['state']=='review' and j['id'] not in self.active and j.get('generated_url') and
                  j['generated_url']==d.get('current') and not j.get('bridge_batch_id') and not j.get('sending') and
                  not any(v.get('job_id') for v in j['variants']),'Záber sa zmenil alebo už bol odoslaný. Obnov stránku.')
            if op=='grade-continue':
                check('analysis' in j and j.get('first_image_task') and j.get('templates'),'Neúplná úloha.')
                j.update(state='ready',grade_approved=True)
                try:return self.change('run',{'ids':[j['id']]})
                except Exception:
                    if j['state']=='ready':j.update(state='review',grade_approved=False)
                    raise
            from PIL import Image,ImageOps
            from io import BytesIO
            settings=values(json.loads(d['values']))
            src=j.get('grade_source') or j['generated_url']
            result=src
            if any(settings):
                with Image.open(self.path(src)) as orig, Image.open(BytesIO(b)) as edited:
                    check(edited.format=='PNG' and edited.size==ImageOps.exif_transpose(orig).size and not edited.is_animated,'Rozlíšenie sa nezhoduje s originálom.')
                    edited.verify()
                result=self.asset(Path(j['folder'])/('Start-edit-'+uid()[:12]),b)
            j.update(grade_source=src,grade_values=settings,generated_url=result,stage='Úvodná snímka čaká na potvrdenie.')
            self.save()
            return dict(url=result)
        if op in ('profile-image','profile-save'):
            ref=self.find(d.get('id'),'refs')
            label=str(d.get('name','')).strip()
            style=d.get('style')
            check(0<len(label)<=80,'Zadaj meno do 80 znakov.')
            check(style in ('normal','goth','milf','skater'),'Neplatný štýl.')
            patch=dict(display_name=label,model_style=style)
            if op=='profile-image':
                from PIL import Image
                from io import BytesIO
                check(b and len(b)<=10485760,'Použi fotku do 10 MB.')
                try:
                    with Image.open(BytesIO(b)) as im:
                        check(im.format in ('PNG','JPEG','WEBP') and im.width*im.height<=50000000)
                        im.verify()
                    with Image.open(BytesIO(b)) as im:im.load()
                except Exception as err:
                    raise ValueError('Fotku sa nepodarilo načítať. Použi PNG, JPG alebo WebP.') from err
                patch['url']=self.asset(self.data/uid(),b)
                for job in db['jobs']:
                    if job.get('ref_id')==ref['id'] and ('templates' in job or job.get('generated_url') or job.get('first_image_task')):
                        job.setdefault('reference_url',ref['url'])
            before=ref.copy()
            ref.update(patch)
            try:self.save()
            except Exception:
                ref.clear()
                ref.update(before)
                raise
            return ref
        if op in ('clothes-add','clothes-rename','clothes-remove'):
            ref=self.find(d.get('id'),'refs')
            rack=ref.setdefault('clothes',[])
            label=str(d.get('name','')).strip()
            if op!='clothes-remove':
                check(0<len(label)<=70,'Zadaj názov oblečenia do 70 znakov.')
                check(not any(x['name'].casefold()==label.casefold() and x['id']!=d.get('item') for x in rack),'Tento názov už používaš.')
            if op=='clothes-add':
                from PIL import Image
                from io import BytesIO
                check(b and len(b)<=10*1024*1024,'Použi JPG, PNG alebo WebP do 10 MB.')
                try:
                    with Image.open(BytesIO(b)) as im:
                        check(im.format in ('PNG','JPEG','WEBP') and im.width*im.height<=50000000)
                        im.verify()
                except Exception as err:
                    raise ValueError('Neplatná fotografia oblečenia.') from err
                item=dict(id=uid(),name=label,url=self.asset(self.data/uid(),b))
                rack.append(item)
            else:
                item=next((x for x in rack if x['id']==d.get('item')),None)
                check(item,'Oblečenie sa nenašlo.')
                if op=='clothes-rename':item['name']=label
                else:
                    for job in db['jobs']:
                        if job.get('ref_id')!=ref['id'] or job.get('garment'):continue
                        if job.get('outfit')==item['id'] or (job.get('outfit')=='random' and len(rack)==1):
                            check(job['state'] in ('done','bridge_finished'),'Outfit je priradený k úlohe. Najprv zmeň jej oblečenie.')
                    rack.remove(item)
            self.save()
            return item
        if op=='model-name':
            ref=self.find(d.get('id'),'refs')
            label=d.get('name','')
            check(isinstance(label,str) and len(label)<=80)
            ref['display_name']=label.strip()
            self.save()
            return ref
        if op=='model-style':
            ref=self.find(d.get('id'),'refs')
            check(d.get('style') in ('normal','goth','milf','skater'),'Neplatný štýl modelky.')
            old=ref.get('model_style','normal')
            ref['model_style']=d['style']
            try: self.save()
            except Exception:
                ref['model_style']=old
                raise
            return dict(id=ref['id'],model_style=ref['model_style'])
        if op=='model-lipstick':
            ref=self.find(d.get('id'),'refs')
            check(ref.get('model_style')=='goth','Rúž je nastaviteľný iba pre Goth.')
            choice=d.get('lipstick')
            check(isinstance(choice,str) and choice in PHOTO_LIPSTICKS,'Neplatná farba rúžu.')
            before=ref.copy()
            ref['goth_lipstick']=choice
            try:self.save()
            except Exception:
                ref.clear()
                ref.update(before)
                raise
            return dict(id=ref['id'],goth_lipstick=choice)
        if op=='desktop-launcher':
            from desktop_launcher import install
            return install()
        if op=='corrected-frame':
            src=self.find(d['id'])
            pic=self.find(d['photo'])
            check(src['kind']=='video' and src['id'] not in self.active and src.get('analysis') is not None)
            check(src.get('video_backend')!='muse','Pre Muse vytvor novú úlohu s potvrdenou cenou; automatické opakovanie nie je povolené.')
            check(pic['kind']=='image' and pic.get('name')=='Úvod '+src['id']+'.png'
                  and pic['state']=='done' and pic.get('generated_url') and pic.get('count')==1)
            prior=[x for x in db['jobs'] if x.get('correction_id')==pic['id']]
            if prior:
                previous=prior[-1]
                check(not previous.get('bridge_batch_id'),'Použi kontrolu pôvodnej dávky.')
                check(previous['id']==d.get('retry_of') and d.get('confirmed_not_started') is True
                      and previous.get('source_url')==src['source_url']
                      and previous['id'] not in self.active and previous['state'] in ('bridge_pending','error')
                      and previous.get('bridge_batch_id') and not previous.get('sending')
                      and not any(v.get('job_id') or v.get('output_url') for v in previous['variants']),
                      'Skontroluj predošlú dávku. Opakovanie nie je bezpečné.')
            else:
                check(not d.get('retry_of'),'Predošlá dávka chýba.')
            self.find(src['ref_id'],'refs')
            v=pic['variants'][0]
            image=v.get('original_output_url') or pic['generated_url']
            check(self.path(image).is_file(),'Opravená snímka chýba na disku.')
            copy={k:src[k] for k in ('kind','source_url','ref_id','frame_url','frame_time','duration',
                                      'outfit','mode','analysis','provider')}
            copy.update(id=uid(),reference_url=src.get('reference_url') or self.find(src['ref_id'],'refs')['url'],model_style=pic.get('model_style',src.get('model_style',self.find(src['ref_id'],'refs').get('model_style','normal'))),name='Oprava · '+src['name'],correction_id=pic['id'],
                        generated_url=image,first_prompt=v.get('prompt',''),first_image_provider=pic['provider'],
                        first_kie_resolution=pic['kie_resolution'],count=1,variants=variants(1),confirmed=True,
                        state='ready',stage='',error='',events=[],progress=0,folder='')
            if prior:
                copy.update(retry_of=previous['id'],name=f"Oprava {len(prior)+1} · {src['name']}")
            db['jobs'].append(copy)
            try:
                self.change('run',{'ids':[copy['id']]})
            except Exception:
                if copy['state']=='ready': db['jobs'].remove(copy)
                raise
            return {'id':copy['id']}
        if op in ('talk-create','talk-send','talk-check','voice-delete'):
            return talk.change(self,op,d)
        if op in ('bridge-dry-run','bridge-queue'):
            check(not self.find(d['id']).get('speech'),'Preklad dokonči v Hovoriacich videách.')
            from bridge_batch import stage
            j=self.find(d['id'])
            check(j['id'] not in self.active,'Najprv počkaj na dokončenie spracovania.')
            check(j.get('video_backend')!='muse','Muse používa priamu KIE.AI cestu, nie ChatGPT.')
            stage_job=dict(j,video_profile=c['video_profile']) if (
                op=='bridge-queue' and j.get('kind')=='video' and 'video_profile' not in j
            ) else j
            result=stage(self,stage_job,dry=op=='bridge-dry-run')
            if op=='bridge-queue' and not (result.get('already_queued') and j.get('bridge_batch_id')==result['batch_id'] and j.get('state')=='bridge_pending'):
                self.mark_bridge_pending(j,result['batch_id'],result.get('profile'))
                self.save()
                self.start_bridge_event(j,result)
            return result
        if op=='preview':
            if d.get('id'):
                j=self.find(d['id'])
                j=dict(j)
                if j.get('kind')=='video':
                    backend=j.get('video_backend') or d.get('video_backend','bridge')
                    j['video_backend']=backend
                    fresh_video_references(j,backend,j.get('video_profile',c['video_profile']))
                ref=next((r for r in db['refs'] if r['id']==j.get('ref_id')),None)
                j.setdefault('model_style',(ref or {}).get('model_style','normal'))
                set_photo_style_snapshot(j,ref)
                if 'templates' not in j and not j.get('face_repair'):j['scene_brief']=True
                data=preview(j,j.get('templates',db['templates']))
                if j['kind']=='video':
                    locked=j.get('first_image_task') or j.get('generated_url')
                    chosen=j.get('first_image_provider') if locked else c['first_image_provider']
                    if chosen in IMAGE_PROVIDERS:
                        draft=dict(j,first_image_provider=chosen,templates=j.get('templates',db['templates']))
                        data['first_frame']=(j.get('first_prompt') if locked else None) or build(draft,'first_frame',j.get('analysis',{}))
                elif j.get('provider') in IMAGE_PROVIDERS:
                    used=next((v['prompt'] for v in j['variants'] if v.get('prompt')),None)
                    if used and j.get('provider')==kie.SEEDREAM and len(used.encode('utf-16-le'))//2>5000 and not any(v.get('job_id') or v.get('output_url') for v in j['variants']):
                        used=None
                    data['photo']=used or build(dict(j,templates=j.get('templates',db['templates'])),'photo',j.get('analysis',{}),1,j['count'])
                if j.get('speech'):
                    data['video']=next((v['prompt'] for v in j['variants'] if v.get('prompt')),None) or talk.prompts._analysis(dict(j['speech'],seconds=__import__('math').ceil(j.get('duration') or 10),mode='standard'),True)
                return data
            check(d.get('mode') in ('standard','lip_sync_dance') and d.get('outfit') in ('reference','reel','random','wardrobe'))
            check(d.get('kind') in ('image','video'))
            selected=d.get('image_provider',kie.GPT26)
            check(selected in IMAGE_PROVIDERS)
            sample=dict(scene_brief=True,kind=d['kind'],model_style=d.get('model_style','normal'),photo_format=d.get('photo_format','post'),mode=d['mode'],outfit=d['outfit'],duration=8,frame_time=0,count=3,
                        provider=selected,first_image_provider=selected,photo_preparation='detailed' if selected==kie.PROVIDER else 'fast',carousel=bool(d.get('carousel')))
            if sample['kind']=='image' and sample['model_style']=='goth' and not sample['carousel']:
                sample['goth_lipstick']=goth_photo_lipstick(next((r for r in db['refs'] if r.get('model_style')=='goth'),None))
            if sample['kind']=='video':
                sample['video_backend']=d.get('video_backend','bridge')
                fresh_video_references(sample,sample['video_backend'],c['video_profile'])
            return preview(sample, prompt_templates(d.get('templates',{})))
        if op=='photo-copy':
            parent=self.find(d.get('id'))
            check(parent.get('kind')=='image' and parent['state'] in ('done','partial','error'))
            index=d.get('index')
            source=parent['source_url']
            if index is not None:
                v=next((x for x in parent['variants'] if x['index']==index and x['state']=='done'),None)
                check(v and v.get('output_url'),'Táto fotka nie je hotová.')
                source=v['output_url']
            check(source in db['assets'] and self.path(source).is_file(),'Zdrojová fotka už nie je dostupná.')
            ref=next((r for r in db['refs'] if r['id']==parent.get('ref_id')),None)
            provider=parent.get('provider')
            if provider not in IMAGE_PROVIDERS:provider=kie.GPT26
            fmt=parent.get('photo_format','post')
            sizes=kie.resolutions(provider,kie.ratio_for_photo(fmt))
            resolution=parent.get('kie_resolution')
            if resolution not in sizes:resolution='2K' if '2K' in sizes else sorted(sizes)[0]
            outfit=(parent.get('garment') or {}).get('id') or parent.get('outfit','reel')
            reset=outfit not in ('reel','reference') and not any(x['id']==outfit for x in (ref or {}).get('clothes',[]))
            count=1 if index is not None else parent.get('count',1)
            out=dict(id=uid(),kind='image',source_url=source,name=parent['name'],ref_id=ref['id'] if ref else '',
                provider=provider,confirmed=True,frame_time=0,duration=0,frame_url='',generated_url='',
                outfit='reel' if reset else outfit,mode='standard',count=count,state='ready',progress=0,
                stage='Uprav nastavenia a spusti generovanie.' if not reset else 'Pôvodný outfit chýba. Skontroluj výber oblečenia.',
                error='',events=[],folder='',variants=variants(count),photo_format=fmt,kie_resolution=resolution,
                photo_preparation='detailed',modifiers=parent.get('modifiers','') if index is None and not parent.get('face_repair') else '',
                carousel=bool(parent.get('carousel') and index is None),copied_from=parent['id'])
            raise_photo(db['jobs'],out)
            db['jobs'].insert(0,out)
        elif op=='carousel':
            parent=self.find(d['id'])
            check(parent['kind']=='image')
            v=next((x for x in parent['variants'] if x['index']==d.get('index') and x['state']=='done'),None)
            check(v and v['output_url'] and self.path(v['output_url']).is_file(),'Hotový obrázok už nie je dostupný.')
            n=d.get('count',3)
            check(type(n)==int and n in (1,3,5,10))
            ref=parent['ref_id'] if any(r['id']==parent['ref_id'] for r in db['refs']) else ''
            out=dict(id=uid(),name='Carousel · '+parent['name'][:120]+' #'+str(v['index']),kind='image',carousel=True,parent_id=parent['id'],parent_index=v['index'],
                source_url=v['output_url'],provider=parent['provider'] if parent['provider'] in IMAGE_PROVIDERS else kie.GPT26,ref_id=ref,confirmed=True,frame_time=0,duration=0,frame_url='',generated_url='',outfit='reel',
                mode='standard',count=n,state='ready',progress=0,stage='Nová séria z hotovej fotky',error='',events=[],folder='',variants=variants(n))
            out['photo_format']=parent.get('photo_format','original')
            out['kie_resolution']=parent.get('kie_resolution','2K')
            out['photo_preparation']='detailed'
            raise_photo(db['jobs'],out)
            db['jobs'].insert(0,out)
        elif op in ('photo-top','photo-cover'):
            j=self.find(d['id'])
            check(j['kind']=='image')
            if op=='photo-top':
                check(j.get('carousel'))
                # Preserve the order of queued work; this flag only affects display.
                raise_photo(db['jobs'],j,pinned=True)
            else:
                index=d.get('index')
                base=j.get('carousel') and index==0 and j.get('source_url') in db['assets']
                check(type(index) is int and (base or any(v['index']==index and v['state']=='done' and v.get('output_url') for v in j['variants'])), 'Tento záber ešte nie je hotový.')
                j['photo_cover']=index
            out=j
        elif op=='upload':
            kind=d['kind']
            check(kind in ['ref','scene','video'])
            check(kind!='ref' or len(db['refs'])<10,'Knižnica je plná.')
            id=uid()
            name=Path(d['name']).name[:180]
            video=kind=='video'
            group=d.get('photo_batch','')
            if group:check(kind=='scene' and isinstance(group,str) and re.fullmatch('[a-f0-9]{32}',group))
            chosen=d.get('ref_id','')
            if chosen:
                check(kind!='ref' and isinstance(chosen,str),'Neplatná vybraná modelka.')
                self.find(chosen,'refs')
            initial_ref=chosen or (db['refs'][0]['id'] if db['refs'] else '')
            url=self.asset(self.data/id,b,video)
            out=dict(id=id,name=name)
            if kind=='ref':
                out.update(url=url)
                out['model_style']='normal'
                db['refs'].append(out)
                for j in db['jobs']:
                    if not j['ref_id'] and j['state'] in ('ready','needs_frame'): j['ref_id']=id
            else:
                n=1 if video else 3
                out.update(kind='video' if video else 'image',provider=kie.GPT26 if video else kie.SEEDREAM,source_url=url,ref_id=initial_ref,
                    confirmed=not video,frame_time=0,duration=0,frame_url='',generated_url='',outfit='reel',mode='standard',count=n,
                    state='needs_frame' if video else 'ready',progress=0,stage='',error='',events=[],folder='',variants=variants(n))
                if video:
                    measured,_=muse.inspect_video(self.path(url))
                    if measured>0:out['duration']=measured
                if not video:
                    out.update(photo_format='post',photo_preparation='detailed',kie_resolution='3K')
                    if group:
                        out['photo_batch']=group
                        db['last_photo_batch']=group
                    raise_photo(db['jobs'],out)
                db['jobs'].append(out)
        elif op in ['job','frame']:
            j=self.find_live_job(d['id'])
            check(j['id'] not in self.active and j['state'] not in ACTIVE)
            check(j['state'] in ('ready','needs_frame'))
            out=j
            if op=='frame':
                start=float(d['time'])
                duration=float(d['duration'])
                check(j['kind']=='video' and 0<=start<=duration and 0<duration<86400)
                j.update(frame_url=self.asset(self.data/uid(),b),frame_time=start,duration=duration,state='ready',confirmed=True)
            else:
                if d.get('ref_id'): self.find(d['ref_id'],'refs')
                patch={}
                if 'frame_look' in d:
                    look=d['frame_look']
                    check(j['kind']=='video' and isinstance(look,str) and (look in ('','manual','original') or
                          (look.startswith('style:') and look[6:] in db.get('frame_styles',{}))),'Neznámy štýl úvodu.')
                    patch.update(frame_look=look,review_frame=look=='manual')
                if 'review_frame' in d:
                    check(j['kind']=='video' and type(d['review_frame'])==bool)
                    patch['review_frame']=d['review_frame']
                if 'modifiers' in d:
                    check(isinstance(d['modifiers'],str) and len(d['modifiers'])<=1500)
                    patch['modifiers']=d['modifiers'].strip()
                for key,allowed in dict(count=[1,3,5,10],mode=['standard','lip_sync_dance'],provider=list(IMAGE_PROVIDERS)).items():
                    if key in d:
                        check(d[key] in allowed)
                        patch[key]=d[key]
                if 'provider' in d:
                    check(j['kind']=='image')
                    if 'photo_preparation' not in d and patch['provider']!=j.get('provider'):
                        if patch['provider'] in (kie.PROVIDER,kie.IDEOGRAM):
                            patch['photo_preparation']='detailed'
                        elif j.get('provider') not in IMAGE_PROVIDERS:
                            patch['photo_preparation']='fast'
                if 'kie_resolution' in d:
                    check(j['kind']=='image' and isinstance(d['kie_resolution'],str) and d['kie_resolution'] in (kie.RESOLUTIONS|{'3K'}))
                    patch['kie_resolution']=d['kie_resolution']
                if 'photo_preparation' in d:
                    check(j['kind']=='image' and d['photo_preparation'] in ('fast','detailed'))
                    patch['photo_preparation']=d['photo_preparation']
                if j['kind']=='image' and patch.get('provider',j['provider']) not in FAST_PHOTO_PROVIDERS:
                    check(d.get('photo_preparation')!='fast','Tento model potrebuje rozbor Gemini.')
                    patch['photo_preparation']='detailed'
                if 'photo_format' in d:
                    check(j['kind']=='image' and isinstance(d['photo_format'],str) and d['photo_format'] in (*FORMATS,'original'))
                    patch['photo_format']=d['photo_format']
                if j['kind']=='image' and any(k in patch for k in ('provider','photo_format','kie_resolution')):
                    model=patch.get('provider',j['provider'])
                    ratio=kie.ratio_for_photo(patch.get('photo_format',j.get('photo_format','original')))
                    allowed_sizes=kie.resolutions(model,ratio)
                    if 'kie_resolution' in patch:
                        check(patch['kie_resolution'] in allowed_sizes,'Nepodporované rozlíšenie pre zvolený model a formát.')
                    elif j.get('kie_resolution','2K') not in allowed_sizes:
                        patch['kie_resolution']='2K'
                if 'ref_id' in d: patch['ref_id']=d['ref_id']
                changed='ref_id' in patch and patch['ref_id']!=j.get('ref_id')
                choice=d.get('outfit',j.get('outfit','reel'))
                if changed and 'outfit' not in d and choice not in ('reel','reference'):choice='reel'
                if choice not in ('reel','reference'):
                    closet_item(self.find(patch.get('ref_id',j.get('ref_id')),'refs'),choice)
                if j.get('face_repair'):check(choice=='reel','Pri oprave tváre zachovaj pôvodné oblečenie.')
                patch['outfit']=choice
                if j['kind']=='image':
                    if d.get('face_repair') is True:
                        check(choice=='reel' and j['name'].startswith('Úvod '))
                        patch['face_repair']=True
                    patch['photo_preparation']='fast' if (patch.get('face_repair') or j.get('face_repair')) and choice=='reel' else 'detailed'
                if 'count' in patch: patch['variants']=variants(int(patch['count']))
                if 'ref_id' in patch and patch['ref_id']!=j.get('ref_id'):
                    j.pop('model_style',None)
                    j.pop('goth_lipstick',None)
                if 'speech' in d:
                    check(j['kind']=='video' and not j.get('bridge_batch_id') and not j.get('first_image_task') and not j.get('generated_url'))
                    patch['speech']=None if d['speech'] is None else talk.settings(d['speech'])
                if j['kind']=='video' and patch.get('mode',j.get('mode'))!='standard':
                    patch['speech']=None
                j.update(patch)
        elif op=='delete-ref':
            used=[j for j in db['jobs'] if j['ref_id']==d['id']]
            check(all(j['state'] in ('ready','needs_frame','done') for j in used),'Referenciu potrebuje nedokončená úloha.')
            db['refs'].remove(self.find(d['id'],'refs'))
            for j in used:
                if not j.get('archived_at') and j['state']!='done': j['ref_id']=''
        elif op=='settings':
            check(not self.active,'Počkaj na dokončenie rozbehnutých úloh.')
            cfg={k:d.get(k,c[k]) for k in c}
            check(isinstance(cfg['video_profile'],str) and cfg['video_profile'] in bridge_event.PROFILES,'Vyber platný profil ChatGPT.')
            if d.get('video_profile')=='p2':
                check(bridge_event.deployment(self.data,'p2'),bridge_event.P2_DISABLED)
            check(cfg['first_image_provider'] in (*IMAGE_PROVIDERS,''),'Neplatný model úvodného obrázka.')
            check(isinstance(cfg['first_kie_resolution'],str) and cfg['first_kie_resolution'] in kie.resolutions(cfg['first_image_provider'],'9:16'),'Vyber podporované rozlíšenie úvodného obrázka.')
            check(all(re.fullmatch(r'[\w.-]{1,100}',cfg[k]) for k in ['image_model','image_quality','image_size']))
            check(type(cfg['parallelism']) is int and 1<=cfg['parallelism']<=6,'Súbežne môže bežať 1 až 6 úloh.')
            check(all(type(cfg[k]) is bool for k in ['unlimited','allow_paid']))
            check(math.isfinite(cfg['max_video_credits']) and cfg['max_video_credits']>=0)
            check(Path(cfg['output_dir']).is_absolute() and not cfg['output_dir'].startswith('\\\\'),'Zadaj úplnú miestnu cestu.')
            Path(cfg['output_dir']).mkdir(exist_ok=True,parents=True)
            for k in ['kie']:
                if d.get(k+'_key','').strip(): self.keys.set(k,d[k+'_key'].strip())
            if c['parallelism']!=cfg['parallelism']:
                self.slots=threading.BoundedSemaphore(cfg['parallelism'])
            c.update(cfg)
        elif op=='templates':
            db['templates']=prompt_templates(d['templates'])
        elif op=='open-desktop':
            from desktop_export import destination,folders
            folder=destination()
            if d.get('ref_id'):
                folder=folders(self,self.find(d['ref_id'],'refs')['id'])
            elif d.get('id'):
                j=self.find(d['id'])
                folder=folders(self,j['ref_id'],j)/('Fotky' if j['kind']=='image' else 'Videá')
            folder.mkdir(parents=True,exist_ok=True)
            os.startfile(str(folder))
        elif op=='open-folder':
            folder=Path((self.find(d['id'])['folder'] if d.get('id') else '') or c['output_dir'])
            folder.mkdir(parents=True,exist_ok=True)
            os.startfile(str(folder))
        elif op=='pause':
            for j in db['jobs']:
                if not j.get('archived_at') and j['state']=='queued' and j['id'] not in self.active: j['state']='paused'
                elif j['id'] in self.active: j['stop']=True
        elif op in ('run','retry'):
            retry=op=='retry'
            jobs=[self.find_live_job(d['id'])] if retry else [j for j in db['jobs'] if not j.get('archived_at') and (not d.get('ids') or j['id'] in d['ids']) and j['state'] in ('ready','paused')]
            check(jobs,'Žiadne pripravené úlohy.')
            if d.get('flash_retry'):
                failed=jobs[0]
                check(retry and failed['kind']=='image' and failed['state']=='error'
                      and '503' in failed.get('error','') and failed.get('analysis_prompt')
                      and 'analysis' not in failed and not failed.get('sending') and not failed.get('generated_url')
                      and all(not v.get('job_id') and not v.get('output_url') and v['state']=='pending' for v in failed['variants']),
                      'Záložný rozbor sa dá použiť iba po chybe 503 pred generovaním.')
            already={}
            profiles={}
            backends={}
            budgets={}
            auth_retries={}
            grades={}
            for j in jobs:
                check(j['id'] not in self.active and j['confirmed'] and (not retry or j['state'] in ('error','partial')))
                video=j['kind']=='video'
                if video:
                    backend=j.get('video_backend') or ('bridge' if j.get('bridge_batch_id') or j.get('video_profile') else d.get('video_backend','bridge'))
                    check(backend in ('bridge','muse'),'Neplatný model videa.')
                    backends[j['id']]=backend
                    if j.get('speech'):
                        check(j.get('mode')=='standard' and backend=='bridge' and not j.get('bridge_batch_id')
                              and not bridge.staged_profile(self,j) and not any(v.get('job_id') or v.get('output_url') for v in j['variants']),
                              'Pre zmenu jazyka vyber nové štandardné video bez Muse.')
                        talk.key(self)
                        if not j.get('speech_voice'):talk.audio(self,j['speech'])
                    elif backend=='muse':
                        check(not j.get('bridge_batch_id'),'Táto dávka už bola odoslaná cez ChatGPT.')
                        check(not j.get('sending') and not any(v.get('state') in ('uncertain','submitting') and not v.get('job_id') for v in j['variants']), 'Neisté odoslanie Muse sa neopakuje.')
                        seconds=muse.duration(j['duration'])
                        terminal=[v for v in j['variants'] if v.get('muse_terminal')]
                        if terminal:
                            check(retry and d.get('muse_auth_retry') is True and len(terminal)==1 and muse.auth_rejected(terminal[0]),'Muse odmietlo výsledok; tento job sa neopakuje.')
                            auth_retries[j['id']]=terminal[0]
                        total=seconds*muse.RATE*len(j['variants'])
                        if j.get('video_backend')!='muse':
                            quotes=d.get('muse_quotes') or {}
                            check(isinstance(quotes,dict) and type(quotes.get(j['id'])) is int and quotes[j['id']]==total,'Potvrď odhad ceny Muse pre túto úlohu.')
                            budgets[j['id']]=total
                        else:
                            check(j.get('muse_budget')==total,'Chýba pôvodné potvrdenie ceny Muse.')
                    else:
                        check(not any(v.get('job_id') for v in j['variants']),'Táto úloha už má výsledok alebo ID z priameho Higgsfieldu. Nepošlem ju druhýkrát.')
                        confirmed=bridge.staged_profile(self,j)
                        if confirmed:
                            already[j['id']]=confirmed
                            continue
                        profile=j.get('video_profile',c['video_profile'])
                        check(profile in bridge_event.PROFILES,'Vyber platný profil ChatGPT.')
                        if profile=='p2':
                            check(bridge_event.deployment(self.data,'p2'),bridge_event.P2_DISABLED)
                        profiles[j['id']]=profile
                ref=self.find(j['ref_id'],'refs')
                if video and 'auto_grade' not in j and not j.get('review_frame') and not j.get('generated_url'):
                    look=j.get('frame_look','')
                    style=look[6:] if look.startswith('style:') else '' if look else ref.get('default_grade','')
                    check(not style or style in db.get('frame_styles',{}),'Uložený štýl už neexistuje.')
                    grades[j['id']]=(style,db['frame_styles'][style][:] if style else None)
                if (not video or not j.get('generated_url') and not j.get('first_image_task')) and has_clothes(j) and 'templates' in j and not j.get('scene_brief') and not j.get('carousel') and not j.get('face_repair'):
                    check(all(v.get('job_id') or v.get('state')=='done' for v in j['variants']),'Táto stará úloha nemá overené poradie oblečenia. Vytvor novú fotku s rozborom.')
                if not j.get('carousel') and not j.get('garment'):closet_item(ref,j.get('outfit','reel'))
                if video:
                    if not j.get('speech') and backends.get(j['id'])!='muse':check(bridge.bridge_ready(),'Mostík do ChatGPT nie je pripravený. Priamy Higgsfield sa nepoužije.')
                    check(4<=j['duration']<=30,'Pre video použi dĺžku 4 až 30 sekúnd.')
                    chosen=(j.get('first_image_provider') if j.get('first_image_task') else None) or c['first_image_provider']
                    if not j.get('generated_url'):
                        check(chosen in IMAGE_PROVIDERS,'Vyber model KIE.AI pre úvodný obrázok. Staré odoslania sa nemenia.')
                    keys=(['kie'] if 'analysis' not in j else [])+([IMAGE_PROVIDERS[chosen]] if not j.get('generated_url') else [])
                    if backends.get(j['id'])=='muse' and 'kie' not in keys:keys.append('kie')
                else:
                    check(j['provider'] in IMAGE_PROVIDERS,'Vyber model KIE.AI. Historický výsledok zostáva zachovaný.')
                    keys=(['kie'] if j.get('photo_preparation')!='fast' and 'analysis' not in j else [])+[IMAGE_PROVIDERS[j['provider']]]
                if keys or not video: check(c['allow_paid'],'Príprava potrebuje API. Povoľ ju v nastaveniach.')
                for k in keys:check(self.keys.get(k),'Chýba API kľúč pre '+k+'.')
            for j in jobs:
                if j['id'] in already:
                    self.mark_bridge_pending(j,bridge.batch_id_for_job(j),already[j['id']])
                    continue
                if j['id'] in grades:
                    j['auto_grade_name'],j['auto_grade']=grades[j['id']]
                if j.get('speech') and not j.get('speech_voice'):
                    j['speech_voice']=talk.audio(self,j['speech'])
                if j['id'] in profiles:
                    j['video_profile']=profiles[j['id']]
                if j['id'] in backends:
                    j['video_backend']=backends[j['id']]
                    fresh_video_references(j,backends[j['id']],profiles.get(j['id'],j.get('video_profile','main')))
                if j['id'] in budgets: j['muse_budget']=budgets[j['id']]
                if j['id'] in auth_retries:
                    auth_retries[j['id']].update(state='pending',muse_terminal=False,error='')
                if 'templates' not in j and not j.get('generated_url') and not j.get('first_image_task'):
                    j['scene_brief']=not j.get('face_repair') or has_clothes(j)
                    if j['kind']=='image' and j['scene_brief']:j['photo_preparation']='detailed'
                    garment=None if j.get('carousel') else closet_item(self.find(j['ref_id'],'refs'),j.get('outfit','reel'),True)
                    if garment:j['garment']=garment.copy()
                j.setdefault('model_style',self.find(j['ref_id'],'refs').get('model_style','normal'))
                selected=self.find(j['ref_id'],'refs')
                set_photo_style_snapshot(j,selected)
                j.setdefault('reference_url',selected['url'])
                from desktop_export import model_name
                j['model_dir']=model_name(selected,db['refs'])
                j.setdefault('templates',db['templates'].copy())
                if j['kind']=='video' and not j.get('first_image_task') and not j.get('generated_url'):
                    j['first_image_provider']=c['first_image_provider']
                    j['first_kie_resolution']=c['first_kie_resolution']
                j['flash_retry']=bool(d.get('flash_retry'))
                j.update(state='queued',stop=False,error='',stage='Čaká v poradí')
            self.save()
            self.schedule()
        else: raise ValueError('Neznáma operácia.')
        self.save()
        return out

    def schedule(self):
        for j in self.db['jobs']:
            if len(self.active)>=self.db['config']['parallelism']: break
            if not j.get('archived_at') and j['state']=='queued' and j['id'] not in self.active:
                self.active.add(j['id'])
                threading.Thread(target=self.process,args=(j,),daemon=True).start()

    def process_photos(self,j,folder,ref,src,analysis,stop_check):
        provider=j['provider']
        check(provider in IMAGE_PROVIDERS,'Historický poskytovateľ je vypnutý.')
        rows=j['variants']
        pending=[v for v in rows if v['state']!='done']
        check(not any(v['state'] in ('uncertain','submitting') and not v['job_id'] for v in pending),
              'Pred ďalším spustením over neisté odoslanie.')
        failed=threading.Event()
        key=self.keys.get('kie')
        total=len(rows)

        def publish():
            done=sum(v['state']=='done' for v in rows)
            active=sum(v['state'] in ('running','submitting') for v in rows)
            msg=f"{kie.LABELS[provider]} · spracúva sa {active} · hotové {done}/{total}"
            if total==1 and active:
                stage={'waiting':'čaká na prijatie','queuing':'čaká v rade','generating':'generuje obrázok'}.get(rows[0].get('kie_stage'))
                if stage:msg=kie.LABELS[provider]+' · '+stage
            if j.get('stage')!=msg:
                j['events'].append(dict(time=time.strftime('%H:%M:%S'),message=msg))
            j.update(state='image',stage=msg,progress=int(100*done/total))
            self.save()

        def run_variant(v):
            i=v['index']
            with self.slots:
                try:
                    with self.lock:
                        stop_check()
                        if not v['job_id'] and failed.is_set():
                            return
                        if not v['job_id']:
                            v['prompt']=build(j,'photo',analysis,i,total)
                        (folder/f'Variant_{i:02}.txt').write_text(v['prompt'],encoding='utf8')
                        v.update(state='running' if v['job_id'] else 'submitting',error='')
                        publish()
                    if not v['job_id']:
                        inputs=media_for(j,ref,src,self.path)
                        extra={}
                        if provider==kie.IDEOGRAM and j.get('photo_format','original')=='original':
                            from PIL import Image, ImageOps
                            with Image.open(src) as im:
                                extra['source_size']=ImageOps.exif_transpose(im).size
                        task=kie.submit(inputs,v['prompt'],j.get('kie_resolution','2K'),
                                        kie.ratio_for_photo(j.get('photo_format','original')),
                                        key,stop_check,provider=provider,**extra)
                        with self.lock:
                            v.update(job_id=task,state='running')
                            self.save()
                    def on_status(state):
                        stop_check()
                        if total==1 and v.get('kie_stage')!=state:
                            with self.lock:
                                v['kie_stage']=state
                                publish()
                    blob=kie.wait(v['job_id'],key,on_status,provider=provider)
                    formatted=export_photo(blob,j.get('photo_format'))
                    with self.lock:
                        if formatted!=blob:
                            v['original_output_url']=self.asset(folder/f'Original_{i:02}',blob)
                        url=self.asset(folder/f'Variant_{i:02}',formatted,False)
                        v.update(state='done',output_url=url,path=str(self.path(url)))
                        j['generated_url']=next(x['output_url'] for x in rows if x['state']=='done')
                        publish()
                except Pause:
                    with self.lock:
                        if not v['job_id']:
                            v['state']='pending'
                        self.save()
                except Exception as exc:
                    failed.set()
                    with self.lock:
                        unknown=v['state']=='submitting' and not v['job_id'] and not isinstance(exc,api.Rejected)
                        msg=str(exc)[:300] if isinstance(exc,(ValueError,RuntimeError,TimeoutError)) else type(exc).__name__
                        v.update(state='uncertain' if unknown else 'error',error=msg)
                        publish()

        with self.lock:
            stop_check()
            for v in pending:
                v.update(state='pending',error='')
            publish()
        if pending:
            with ThreadPoolExecutor(max_workers=min(len(pending),self.db['config']['parallelism'])) as pool:
                list(pool.map(run_variant,pending))
        with self.lock:
            unknown=any(v['state']=='uncertain' for v in rows)
            errors=[f"#{v['index']} {v['error']}" for v in rows if v['state'] in ('error','uncertain')]
            if errors:
                state='uncertain' if unknown else 'partial' if any(v['state']=='done' for v in rows) else 'error'
                prefix='Odoslanie je neisté. Over účet KIE.AI. ' if unknown else ''
                j.update(state=state,error=prefix+' · '.join(errors),stage='Spracovanie sa zastavilo')
            elif all(v['state']=='done' for v in rows):
                j.update(state='done',progress=100,stage='Hotovo',error='')
            else:
                raise Pause()

    def process_muse(self,j,folder,ref,src,analysis,stop_check,step):
        seconds=muse.duration(j['duration']); dance=j['mode']=='lip_sync_dance'; rows=j['variants']
        check(j.get('muse_budget')==muse.RATE*seconds*len(rows) and self.db['config']['allow_paid'],'Chýba schválený rozpočet Muse.')
        check(not any(v.get('muse_terminal') or (v.get('state') in ('uncertain','submitting') and not v.get('job_id')) for v in rows),'Neoverená alebo odmietnutá úloha Muse sa neopakuje.')
        for v in rows:
            if v.get('state')=='done' or v.get('job_id'):continue
            existing=v.get('prompt')
            if existing:
                try: prepared=isinstance(json.loads(existing),dict) and 'muse_opening' in json.loads(existing)
                except (TypeError,ValueError):prepared=False
                if prepared:
                    muse.require_prompt(existing)
                    (folder/f"Variant_{v['index']:02}.json").write_text(existing,encoding='utf8')
                    continue
            original=build(j,'video',analysis,v['index'],len(rows))
            v['prompt']=original
            (folder/f"Variant_{v['index']:02}.json").write_text(original,encoding='utf8')
            v['prompt']=muse.prompt_for(original,dance,seconds)
            (folder/f"Variant_{v['index']:02}.json").write_text(v['prompt'],encoding='utf8')
        self.save()
        assets=None
        for v in rows:
            if v.get('state')=='done':continue
            stop_check()
            try:
                if not v.get('job_id'):
                    if assets is None:
                        step('video','Muse · nahrávam referencie',35)
                        assets=muse.prepare(ref,self.path(j['generated_url']),src,dance,self.keys.get('kie'),stop_check,self.data,single=j.get('muse_reference_mode')==MUSE_FRAME_VIDEO_POLICY)
                    body=muse.payload(*assets,v['prompt'],seconds)
                    stop_check()
                    with self.lock:
                        check(self.db['config']['allow_paid'],'Platené generovanie nie je povolené.')
                        v.update(state='submitting',error='');self.save()
                    try:task=muse.submit(body,self.keys.get('kie'))
                    except api.Rejected:
                        with self.lock:v.update(state='error',muse_terminal=True);self.save()
                        raise
                    except Exception:
                        with self.lock:v.update(state='uncertain',error='Odoslanie Muse je neisté; neodosielaj znova.');self.save()
                        raise
                    with self.lock:v.update(state='running',job_id=task,error='');self.save()
                def report(state):
                    labels={'waiting':'čaká','queuing':'čaká v rade','generating':'generuje'}
                    msg=f"Muse Video 2.0 · {labels[state]} · {v['index']}/{len(rows)}"
                    if j.get('stage')!=msg:step('video',msg,35+int(60*sum(x['state']=='done' for x in rows)/len(rows)))
                    else:stop_check()
                blob=muse.wait(v['job_id'],self.keys.get('kie'),report)
                with self.lock:
                    path=folder/f"Muse-{v['index']:02}.mp4"
                    url=self.asset(path,blob,video=True)
                    v.update(state='done',output_url=url,path=str(path),error='');self.save()
            except Pause:
                raise
            except muse.TerminalFailure as exc:
                with self.lock:v.update(state='error',muse_terminal=True,error=str(exc));self.save()
                raise
            except Exception as exc:
                with self.lock:
                    if v.get('state')!='uncertain':v.update(state='error',error=str(exc)[:300])
                    self.save()
                raise
        step('done','Muse Video 2.0 · hotovo',100)
        from desktop_export import export_ready
        try:export_ready(self,j)
        except Exception:pass # background export worker retries local copies only

    def process(self,j):
        with (self.slots if j['kind']=='video' else nullcontext()):
            self._process(j)

    def _process(self,j):
        c=self.db['config']
        v=None
        def step(state,msg,progress):
            with self.lock:
                if j.get('stop'): raise Pause()
                j.update(state=state,stage=msg,progress=progress)
                j['events'].append(dict(time=time.strftime('%H:%M:%S'),message=msg))
                self.save()
        def prompt(key,*args):
            return build(j,key,*args)
        def stop_check():
            with self.lock:
                if j.get('stop'): raise Pause()
        def before_video_api():
            stop_check()
            if j.get('kind')=='video' and not j.get('speech') and j.get('video_backend')!='muse' and j.get('video_profile')=='p2':
                if not bridge_event.deployment(self.data,'p2'):
                    raise api.Rejected(bridge_event.P2_DISABLED)
        def kie_progress(suffix,progress):
            labels={'waiting':'čaká vo fronte','queuing':'čaká vo fronte','generating':'generuje'}
            def report(state):
                stage=kie.LABELS[j['first_image_provider'] if j['kind']=='video' else j['provider']]+': '+labels[state]+suffix
                if j.get('stage')!=stage: step('image',stage,progress)
                else: stop_check()
            return report
        try:
            video=j['kind']=='video'
            if video and not j.get('speech') and j.get('video_backend')!='muse' and j.get('video_profile')=='p2':
                # Verification can be withdrawn after the job entered the local queue.
                check(bridge_event.deployment(self.data,'p2'),bridge_event.P2_DISABLED)
            n=j['count']
            ref=self.path(j.get('reference_url') or self.find(j['ref_id'],'refs')['url'])
            src=self.path(j['source_url'])
            if not j['folder']: j['folder']=str(Path(c['output_dir'])/j.get('model_dir','Modelka-'+j['ref_id'][:10])/('Videá' if video else 'Fotky')/j['id'][:12])
            folder=Path(j['folder'])
            folder.mkdir(parents=True,exist_ok=True)
            if not video and j.get('carousel') and j.get('photo_format') in FORMATS and not j.get('carousel_base_url'):
                base=export_photo(src.read_bytes(),j['photo_format'])
                with self.lock:
                    j['carousel_base_url']=self.asset(folder/'Carousel_base',base)
                    self.save()
            fast_photo=not video and j.get('photo_preparation')=='fast' and j['provider'] in FAST_PHOTO_PROVIDERS
            if not fast_photo and 'analysis' not in j:
                step('analyzing','KIE.AI: Gemini analyzuje video' if video else 'KIE.AI: Gemini 3.8 Flash analyzuje obrázok' if j.get('flash_retry') else 'KIE.AI: Gemini analyzuje obrázok',5)
                j['analysis_prompt']=prompt('video_analysis' if video else 'image_analysis',n)
                analysis_cfg=dict(c,flash_retry=j.get('flash_retry',False),photo_analysis=not video,analysis_duration=j.get('duration'),
                                  analysis_cache=self.data,analysis_stop=before_video_api if video else stop_check)
                if video: before_video_api()
                with (nullcontext() if video else self.slots):
                    stop_check()
                    j['analysis']=api.analyze(src,j['analysis_prompt'],analysis_cfg,self.keys.get('kie'))
                check(isinstance(j['analysis'],dict),'Gemini nevrátilo JSON objekt.')
                self.save()
            a={} if fast_photo else j['analysis']
            if j.get('scene_brief') and not j.get('generated_url'):
                check(a and any(a.get(k) for k in ('summary','subject','pose','chosen_frame','scene','environment','camera')),'Rozbor neobsahuje scénu. Generovanie sa nespustilo.')
            if not fast_photo:
                (folder/'Rozbor.json').write_text(json.dumps(a,ensure_ascii=False,indent=2),encoding='utf8')
            if video and not j['generated_url']:
                chosen=j.get('first_image_provider') or c['first_image_provider']
                check(chosen in IMAGE_PROVIDERS,'Neplatný model úvodného obrázka.')
                name=kie.LABELS[chosen]
                step('image',name+' pripravuje úvodnú snímku',20)
                text=j.get('first_prompt') if j.get('first_image_task') else None
                if not text:
                    structure=prompt('first_frame',a)
                    text=structure
                    j['first_prompt']=text
                    (folder/'Start-prompt.txt').write_text(text,encoding='utf8')
                paths=media_for(j,ref,self.path(j['frame_url']),self.path)
                if not j.get('first_image_task'):
                    kie.verify_images(paths,text)
                    before_video_api()
                    j['sending']=True
                    self.save()
                    task=kie.submit(paths,text,j.get('first_kie_resolution','2K'),'9:16',
                                    self.keys.get('kie'),before_video_api,provider=chosen)
                    j.update(first_image_task=task,sending=False)
                    self.save()
                blob=kie.wait(j['first_image_task'],self.keys.get('kie'),
                              kie_progress(' · úvodná snímka',20),provider=chosen)
                with self.lock:
                    j.update(generated_url=self.asset(folder/'Start',blob),sending=False)
                    self.save()
            if video:
                if j.get('auto_grade') and not j.get('grade_source'):
                    step('image','Používam štýl · '+j['auto_grade_name'],32)
                    base=j['generated_url']
                    edited=grade_local(self.path(base),j['auto_grade'])
                    with self.lock:
                        target=self.asset(folder/'Start-styled',edited) if edited else base
                        j.update(grade_source=base,generated_url=target,grade_values=j['auto_grade'][:])
                        self.save()
                    stop_check()
                with self.lock:
                    if j.get('review_frame') and not j.get('grade_approved'):
                        step('review','Uprav úvodnú snímku alebo potvrď originál.',30)
                        return
                    if j.get('speech'):
                        stop_check()
                        talk.skit(self,j)
                        return
                    if j.get('video_backend')=='muse':
                        step('video','Muse Video 2.0 · KIE.AI',35)
                    else:
                        step('video','Pripravujem odovzdanie cez ChatGPT',35)
                    if j.get('correction_id'):
                        original=self.path(j['generated_url'])
                        (folder/('Start'+original.suffix)).write_bytes(original.read_bytes())
                        (folder/'Start-prompt.txt').write_text(j['first_prompt'],encoding='utf8')
                    for v in j['variants']:
                        if not v.get('prompt'):v['prompt']=prompt('video',a,v['index'],n)
                        (folder/f"Variant_{v['index']:02}.json").write_text(v['prompt'],encoding='utf8')
                    if j.get('video_backend')!='muse':
                        queued=bridge.stage(self,j,dry=False,worker=True)
                        self.mark_bridge_pending(j,queued['batch_id'],queued.get('profile'))
                        self.save()
                        self.start_bridge_event(j,queued)
                if j.get('video_backend')=='muse':
                    self.process_muse(j,folder,ref,src,a,stop_check,step)
                return
            self.process_photos(j,folder,ref,src,a,stop_check)
        except Pause:
            if v and v['state']=='submitting' and not v.get('job_id'):
                v['state']='pending'
            j.update(sending=False,state='paused',stage='Pozastaven\u00e9',error='Spracovanie sa pozastavilo. \u010eal\u0161ie kroky neboli spusten\u00e9.')
        except Exception as e:
            uncertain=((j.get('sending') or (v and v['state']=='submitting' and not v['job_id'])) and not isinstance(e,api.Rejected)) or any(x.get('state')=='uncertain' for x in j['variants'])
            msg=(str(e)[:300] if isinstance(e,(ValueError,RuntimeError,TimeoutError)) else type(e).__name__+' – skontroluj pripojenie a nastavenia.')
            if uncertain: msg='Odoslanie je neisté. Skontroluj účet. '+msg
            if v and v['state']!='done': v.update(state='uncertain' if uncertain else 'error',error=msg)
            j.update(sending=False,error=msg,state='uncertain' if uncertain else 'partial' if any(x['state']=='done' for x in j['variants']) else 'error')
        finally:
            with self.lock:
                j['stop']=False
                self.active.discard(j['id'])
                self.save()
                self.schedule()
