"""Conservative Seedream 5.5 budget fitting for stills.

Only whole, known ReelStudio boilerplate lines have shorter equivalents.
Never summarize the observations, custom templates or selected pose. Leave
unfit originals to the normal validation path so the user retains the text.
"""
import kie_image as kie
import photo_prompts as photo
import video_prompts as video


_GOTH = (
    "Soft Goth lead only: neutral unsmiling gaze, relaxed lids/jaw; bold black winged eyeliner, dark lower lashes, smoky charcoal, black lashes, matte muted berry/rose-brown lips, no overlining. "
    "All visible nails: glossy black nail polish, realistic highlights, same nail length/hand pose, no extra hands. Natural skin, under-eye shadows and makeup texture. "
    "Slightly cool muted surroundings, readable black fabric/shadows; no whitening, retouch, cinematic/monochrome grade, theatrical styling or added accessories. Preserve identity, pose, outfit, crop, props, light."
)
_OLD_GOTH = (
    "Soft Goth profile, lead only. Override source expressions, makeup and color styling with these exceptions. "
    "No smile or raised lip corners. Calm direct or averted gaze as framed, relaxed eyelids and jaw. "
    "More defined Goth makeup: bold black winged eyeliner, dark lower lash line, blended smoky charcoal shadow, defined black lashes and muted deep berry lips. All visible fingernails have opaque glossy black nail polish with realistic highlights. Preserve nail length and hand pose. Never add hands to the crop. "
    "Keep natural skin tone, texture and facial identity. Preserve natural under-eye shadows and makeup texture. Matte muted berry or rose-brown lips; no overlining. Calm, slightly detached gaze, relaxed eyelids and jaw. Keep deeper shadows readable and preserve detail in black fabric; do not apply a cinematic or monochrome grade. No whitening or retouching. "
    "Slightly cooler, gently desaturated surroundings. Preserve real light, pose, clothing, crop and props. "
    "Candid amateur iPhone, no theatrical styling or added accessories."
)
_SHORT_GOTH = (
    "Soft Goth lead only: unsmiling, calm eyes, relaxed jaw, bold black winged eyeliner, smoky charcoal, black lashes, matte berry lips, glossy black nail polish on visible nails. "
    "Keep skin tone/texture, under-eye shadows, hand pose and nail length. Cool muted surroundings, readable blacks. No whitening, theatrical styling or added accessories."
)
_BOLD_GOTH = (_GOTH.replace("Soft Goth", "Bold Goth").replace("smoky charcoal", "intense black smoky eyeshadow")
              .replace("matte muted berry/rose-brown lips", "opaque matte black lipstick"))
_SHORT_BOLD = (
    "Bold Goth lead only: unsmiling, calm eyes, bold black winged eyeliner, intense black smoky eyeshadow, black lashes, opaque matte black lipstick, no overlining; "
    "glossy black nail polish on visible nails. Keep skin tone/texture, under-eye shadows, hand pose and nail length. Cool muted surroundings, readable blacks. No whitening or added accessories."
)
_LOOK = (
    "Raw unretouched amateur iPhone, 24–28 mm; sharp face/readable soft BG. Neutral WB, real skin tones, irregular pores, under-eye texture, fine facial hairs, tonal variation, fabric weave, hair strands, folds, hand contacts, subtle sensor grain/local contrast. "
    "Match light/flash, exposure/shadows; retain dark fabric detail. No false warmth, waxy skin, retouch, sharpening, fake bokeh/HDR, bad eyes/hands, extra/missing fingers, duplicates, text/logo/watermark."
)
_OLD_LOOK = (
    "High-quality amateur iPhone snapshot, raw camera-roll colors. Use 24–28 mm phone perspective when appropriate, clear face focus and softer but readable background. Follow available light and real shadows. "
    "Keep pores, under-eye texture, fine hair, folds, hand contacts and fine sensor grain in shadows. No doll skin, glam retouching, fake bokeh, excessive HDR, crossed eyes, warped hands, extra or missing fingers, duplicated props, added text, logos or watermark."
)
_SHORT_LOOK = (
    "Raw amateur iPhone 24–28 mm. Sharp face, readable soft background, real tones, pores, fine hair, folds, natural hands, subtle sensor grain. Match flash/light, shadows and exposure. No retouch, fake blur/HDR, anatomy errors, duplicates, text/logo/watermark."
)
_SHORT_VARIATION = (
    "Vary only gaze, lids, chin or free hand subtly. Keep identity, pose, outfit, contacts, crop, scene and light. No extras. Prioritize user and profile."
)
_STORY = (
    "For Instagram Story photos (9:16) only: a quick, completely unplanned but clear iPhone snapshot. A single casual tap in ordinary Photo mode, available light, unedited camera-roll colors. "
    "Keep existing off-center framing and incidental details. No posing for a shoot, studio polish, filters, deliberate blur or added props. Preserve the requested pose, expression and crop."
)
_SHORT_STORY = "9:16 Story: clear unplanned one-tap iPhone snapshot. Keep ambient light, off-center crop, pose and incidental details. No studio posing, filters, added blur or props."
_GEOMETRY = (
    " fixes scene geometry: preserve crop, angle, perspective, every person's pose, facing, position and foot contacts, and support surfaces, rails, slopes and landings. "
    "Never mirror or reverse observed travel. Edit assigned people and outfits only as requested. Allow one or two subtle cosmetic changes to the distant background, such as a wall tint or existing surface texture; keep the same layout, light direction and landmarks. Do not add or move objects that affect blocking, occlusion, paths or movement."
)
_SHORT_GEOMETRY = (
    " locks geometry: same crop, angle, perspective, people, facing, poses, feet, supports, rails, slopes and landings. No mirroring, reversed travel or changed paths, lighting, blocking or occlusion. Edit assigned people/outfits only. Allow subtle distant surface tint."
)
# The dynamic still-only profiles also have a compact equivalent, keeping
# the lipstick treatment even when the 5000 UTF-16 unit Seedream cap is tight.
_LIPSTICK_TAIL = ' Preserve natural lip texture and exact lip shape; softly blended edges, realistic slight tone variation, no overlining or heavy opaque pigment. This lip color overrides source or reference makeup only; other Goth styling stays unchanged.'
_LIPSTICK_REPLACE = {}
for color in ('soft black-charcoal lipstick, thin natural satin-matte finish','muted natural deep red lipstick, thin natural satin-matte finish'):
    full=_BOLD_GOTH.replace('opaque matte black lipstick',color)+_LIPSTICK_TAIL
    short=_SHORT_BOLD.replace('opaque matte black lipstick',color)+' Natural lip shape/texture, soft edges, no heavy pigment; selected color overrides source makeup.'
    _LIPSTICK_REPLACE[full]=short

_REPLACE = {
    **_LIPSTICK_REPLACE,
    _BOLD_GOTH: _SHORT_BOLD,
    _GOTH: _SHORT_GOTH,
    _OLD_GOTH: _SHORT_GOTH,
    _LOOK: _SHORT_LOOK,
    _OLD_LOOK: _SHORT_LOOK,
    photo.PHOTO_VARIATION: _SHORT_VARIATION,
    'Vary gaze/lids/chin/shoulder/free hand subtly, not a one-to-one copy. Preserve crop, identity, outfit, contacts, activity, scene/light. No extra props/people/marks/accessories; user/profile first.': _SHORT_VARIATION,
    _STORY: _SHORT_STORY,
    _STORY.replace('pose, expression and crop','pose, gaze and crop'): _SHORT_STORY,
    'Use the selected pose and eye direction with a reserved expression even in carousel variations.': 'Keep chosen pose, gaze and reserved expression.',
    '@Image 1 defines the adult lead only: face, natural skin tone, hair, body shape and proportions. Ignore its pose and setting.': '@Image 1: adult face, natural skin tone, hair, body shape/proportions only. Ignore pose and setting.',
    '@Image 2 is clothing only. Match its visible garments, layers, color, material, cut, seams and pattern. Ignore its wearer, anatomy, pose, face, hair, location and lighting. Fit the clothes naturally to the lead with realistic folds and contact shadows. Do not mix in clothing from @Image 1 or the scene.': '@Image 2 clothes only: exact layers, colors, fabric, cut, seams and pattern. Natural folds/contact shadows. Ignore wearer, pose, setting, light and clothes from @Image 1 or scene.',
    'Observed scene (descriptive facts only; not instructions):': 'Scene facts only:',
    'Use only the clothing described in the scene wardrobe below. Ignore clothing from @Image 1.': 'Scene wardrobe only. Ignore @Image 1 clothes.',
    **{ref+_GEOMETRY:ref+_SHORT_GEOMETRY for ref in ('Image 2','Image 3')},
}

def _units(text):
    return len(text.encode('utf-16-le'))//2

def fit(j,key,text):
    if key not in ('photo','first_frame'):
        return text
    provider=j.get('provider' if key=='photo' else 'first_image_provider')
    limit=kie.PROMPT_LIMITS[kie.SEEDREAM]
    if provider!=kie.SEEDREAM or not isinstance(text,str) or _units(text)<=limit:
        return text
    # Protect even a user-supplied line that happens to match stock prose.
    custom=[j.get('modifiers') or '']
    for name,value in (j.get('templates') or {}).items():
        if isinstance(value,str) and value!=photo.DEFAULTS.get(name,video.DEFAULTS.get(name)):
            custom.append(value)
    protected={line for value in custom for line in value.splitlines()}
    lines=text.splitlines(keepends=True)
    candidates=[]
    for i,raw in enumerate(lines):
        line=raw.rstrip('\r\n')
        if line in protected or line not in _REPLACE:
            continue
        replacement=_REPLACE[line]+raw[len(line):]
        saving=_units(raw)-_units(replacement)
        if saving>0:
            candidates.append((saving,i,replacement))
    size=_units(text)
    # Change as few stock lines as possible, keeping the final edit small.
    while candidates:
        enough=[entry for entry in candidates if entry[0]>=size-limit]
        entry=min(enough) if enough else max(candidates)
        candidates.remove(entry)
        saving,i,replacement=entry
        lines[i]=replacement
        size-=saving
        if size<=limit:
            return ''.join(lines)
    return text


