from io import BytesIO

# Output dimensions, independent of the image provider's native sizes.
FORMATS = {'post': (1080, 1350), 'story': (1080, 1920)}
RATIOS = {'post': '4:5', 'story': '9:16'}


def export_photo(blob, preset):
    if preset not in FORMATS:
        return blob
    from PIL import Image, ImageOps

    with Image.open(BytesIO(blob)) as original:
        image = ImageOps.exif_transpose(original)
        if image.size == FORMATS[preset] and original.getexif().get(274, 1) == 1:
            return blob
        image = image.convert('RGBA' if 'A' in image.getbands() or 'transparency' in image.info else 'RGB')
        result = ImageOps.fit(image, FORMATS[preset], method=Image.Resampling.LANCZOS)
        output = BytesIO()
        metadata = {'icc_profile': original.info['icc_profile']} if original.info.get('icc_profile') else {}
        if original.format == 'JPEG':
            result.save(output, 'JPEG', quality=95, subsampling=0, **metadata)
        elif original.format == 'WEBP':
            result.save(output, 'WEBP', quality=95, **metadata)
        else:
            result.save(output, 'PNG', **metadata)
        return output.getvalue()
