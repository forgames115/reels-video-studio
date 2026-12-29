"""GPT Image edit briefs; image positions match the uploaded OpenAI inputs."""
import json

import photo_prompts as photo
import video_prompts as video


_RENDER = (
    'High-quality amateur iPhone capture, raw unedited social-media camera roll. Preserve the chosen composition, existing light, natural warm skin tones and scene colors. Use ordinary 24-28mm phone perspective when consistent with the source, natural face focus when visible and a legible slightly softer background. Keep skin pores, fine hairs and very subtle fine sensor grain in shadows. Avoid grain overlays, beauty filters, waxy skin, added heavy makeup, glamour lighting, fake blur, extreme HDR, distorted anatomy, warped hands, extra or missing fingers, duplicated objects, added text, logos and watermarks.\n\n'
    "Match the way the whole scene was captured. Use Image 2 for the lens position, distance, tilt, "
    "uneven headroom and objects cut off at the edges. Keep the same kind of shot. In an arm's-length "
    "selfie the near arm looks larger and the camera stays outside the picture. In a mirror keep the "
    "reflected grip, phone angle, gaze and overlaps coherent. In a shot taken by someone else keep "
    "that observer's viewpoint. Only include a phone when visible in the scene.\n\n"
    "Let the moment feel lived in. Preserve the small differences between the two sides of the face, "
    "the direction of the pupils and the actual tension in the lips. Let weight settle onto the supporting "
    "foot, seat or elbow. Fingers wrap around objects with believable pressure and tiny contact shadows. "
    "Fabric pulls at seams and bunches at bends. Preserve incidental details in their original positions, "
    "including half-visible objects and distant people. Do not invent clutter or tidy the space.\n\n"
    "Expose the person and the surroundings together. Follow the existing light across hair, face, neck, "
    "clothes and nearby surfaces. Keep hard cast shadows in direct sun, soft transitions under cloud, "
    "or the local color cast of indoor lamps, whichever the scene shows. Allow a bright window to lose "
    "some detail and a backlit face to stay a little dark. Keep small specular highlights localized.\n\n"
    "Match detail to viewing distance. Up close, retain subtle tonal variation around the eyes, natural "
    "lip texture and loose strands where light catches them. At a distance those details merge softly. "
    "Match the face to the focus, noise and resolution of nearby fabric at the same depth. Keep the "
    "background legible with ordinary phone depth of field. In dim areas allow faint shadow noise and "
    "softer fine detail. Keep daylight clean. Avoid beauty filtering, extra makeup, stamped pores, "
    "sharpening halos, simulated portrait blur, studio fill and cinematic grading."
)
_OUTPUT = (
    "Return one full-frame photograph, not a collage. No new text or logos unless explicitly requested; no borders or watermark. "
    "Keep existing scene details and visible product features unless explicitly asked to change them."
)


def _notes(data, fields):
    observed = []
    for key in fields:
        value = photo.kie_note(data.get(key))
        if value:
            observed.append(f"{key.replace('_', ' ').capitalize()}: {value}")
    return "\n".join(observed)


def _custom(templates, defaults, *keys):
    custom = []
    for key in keys:
        value = str(templates.get(key) or "").strip()
        if value and value != defaults[key]:
            custom.append(value)
    return "\n".join(custom)


def photo_edit(job, analysis, index, total):
    data = json.loads(photo.photo_prompt(job, analysis, index, total))
    carousel = bool(job.get("carousel"))
    parts = [
        "Make one real-looking iPhone camera-roll photo of the adult model from Image 1. Use ordinary Photo mode, as captured.",
        "Image 1 controls identity only: keep the same face, skin tone, hair and natural proportions. "
        "Do not copy its pose, outfit or background.",
    ]
    if carousel:
        parts.append("Image 2 is the finished session anchor. Take a new photo a few seconds later. "
                     "Keep its camera axis, location, lighting, outfit, accessories and props. Vary only the requested pose, expression and gaze. Let hair, folds and contact shadows follow that shift.")
    else:
        parts.append("Image 2 is the scene to edit. Treat it as the base photograph, not a mood board. "
                     "Recast only its main subject with the model from Image 1. Keep the existing camera perspective, crop, "
                     "outfit, background, lighting, visible products and their placement. Make the smallest edit that fulfills the request.")

    template_keys = ("photo", "carousel") if carousel else ("photo",)
    custom = _custom(job.get("templates") or {}, photo.DEFAULTS, *template_keys)
    changes = [text for text in (data.get("user_modifiers"), custom) if text]
    if changes:
        parts.append("Requested changes (apply only where specified):\n" + "\n".join(changes))
    direction = _notes(data.get("frame_direction") or {}, ("pose", "expression", "gaze"))
    if direction:
        parts.append("Pose for this image:\n" + direction)
    else:
        parts.append("Preserve the pose, expression and gaze in Image 2 except for explicit changes.")
    observations = _notes(data, ("pose", "expression", "gaze", "wardrobe", "camera", "environment",
                                 "lighting", "scene", "summary"))
    if observations:
        parts.append("Scene observations (use only where consistent with Image 2; never restage it to match the notes):\n" + observations)
    if frame := data.get("output_framing"):
        parts.append(f"Fit the {frame['aspect_ratio']} center crop while retaining the original subject offset and visible face, hands and key product.")
    return "\n\n".join(parts + [_RENDER, photo.PHONE_DETAIL, _OUTPUT])


def first_frame_edit(job, analysis):
    data = json.loads(video.image_prompt(job, analysis))
    outfit = job.get("outfit") == "reference"
    parts = [
        "Create one vertical 9:16 opening still for this video. It should look like a paused iPhone recording. "
        "Recast only the main adult subject. Preserve the slight softness of moving edges where present "
        "and the same detail level across the frame. Never turn a passing expression into a posed portrait.",
        "The only identity is the adult in Image 1. If it is a model sheet use its large portrait for the face. "
        "Replace the entire original head and hair down to the ends. Match Image 1's facial geometry, eyes, "
        "nose, lips, hairline, hair color, texture, fringe, skin tone and natural proportions. Never blend identities. "
        + ("Use its entire visible outfit." if outfit else "Ignore its clothing and background."),
        "Image 2 is the approved still and controls the exact instant, pose, gaze, expression, hand and prop contact, "
        "camera angle, edge crop, light and everyone else in the frame. "
        + ("Ignore the original main subject's outfit." if outfit else "Keep the complete visible outfit from Image 2."),
        ("Freeze the same dance beat and the visible mouth shape. Match the weight shift, hand positions and exact lip opening on this beat."
         if job.get("mode") == "lip_sync_dance" else "Freeze the same candid gesture and mouth state; do not recenter the subject or force eye contact."),
    ]
    custom = _custom(job.get("templates") or {}, video.DEFAULTS, "first_frame",
                     "outfit_reference" if outfit else "outfit_reel")
    if custom:
        parts.append("Requested changes (preserve all other details):\n" + custom)
    if isinstance(data.get("frame_notes"), dict):
        notes = _notes(data["frame_notes"], ("pose", "expression", "composition"))
        if notes:
            parts.append("Movement and composition cues only. Ignore any identity or hair cues here:\n" + notes)
    wardrobe = photo.kie_note(data["scene"].get("reel_wardrobe"))
    if wardrobe and not outfit:
        parts.append("Visible wardrobe details, if consistent with Image 2: " + wardrobe)
    parts.append("Keep the framing, hand positions and key objects. The final person must be recognizable as Image 1 even when Image 2 has a clearer face.")
    return "\n\n".join(parts + [_RENDER, photo.PHONE_DETAIL, _OUTPUT])
