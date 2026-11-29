# Shrinks the textures inside a .glb so the site loads faster: any texture bigger than MAX_SIZE is scaled down, and all of them
# are re-encoded as WebP (glTF's EXT_texture_webp extension, which three.js's GLTFLoader reads). Everything else (geometry,
# names, materials, lights) is copied through byte for byte, so the code that finds parts by name keeps working.
# Run it again after each Blender export (Blender writes 2048px PNGs, which were 8 of the old file's 10 MB):
#   python scripts/compress-textures.py public/CV20.glb public/CV20-web.glb
# needs Pillow (pip install pillow)
import io
import json
import struct
import sys

from PIL import Image

MAX_SIZE = 1024  # px; the textured parts (rug, snowboard, helmet, mousepad) never fill much of the screen
QUALITY = 85


def main(src, dst):
    data = open(src, 'rb').read()
    json_len = struct.unpack_from('<I', data, 12)[0]
    gltf = json.loads(data[20:20 + json_len])
    bin_chunk = data[20 + json_len + 8:]
    views = [bin_chunk[v.get('byteOffset', 0):v.get('byteOffset', 0) + v['byteLength']] for v in gltf['bufferViews']]

    # a texture's alpha only matters if a material using it blends or cuts out; otherwise it's dropped (smaller WebP)
    alpha_images = set()
    for material in gltf.get('materials', []):
        if material.get('alphaMode', 'OPAQUE') != 'OPAQUE':
            for texture_index in texture_indices(material):
                alpha_images.add(gltf['textures'][texture_index]['source'])

    webp_images = set()
    for index, image in enumerate(gltf.get('images', [])):
        if 'bufferView' not in image:
            continue
        original = views[image['bufferView']]
        picture = Image.open(io.BytesIO(original))
        picture.thumbnail((MAX_SIZE, MAX_SIZE), Image.LANCZOS)  # only ever shrinks, keeping the aspect ratio
        picture = picture.convert('RGBA' if index in alpha_images else 'RGB')
        out = io.BytesIO()
        picture.save(out, 'WEBP', quality=QUALITY, method=6)
        if out.tell() < len(original):  # small JPEGs can already beat WebP; leave those alone
            views[image['bufferView']] = out.getvalue()
            image['mimeType'] = 'image/webp'
            webp_images.add(index)
        print(f"{image.get('name', index)}: {len(original) // 1024} KB -> {len(views[image['bufferView']]) // 1024} KB")

    # point textures at their WebP through the extension (core glTF only allows PNG and JPEG in `source`)
    for texture in gltf.get('textures', []):
        if texture.get('source') in webp_images:
            texture.setdefault('extensions', {})['EXT_texture_webp'] = {'source': texture.pop('source')}
    if webp_images:
        for key in ('extensionsUsed', 'extensionsRequired'):
            gltf[key] = sorted(set(gltf.get(key, [])) | {'EXT_texture_webp'})

    # lay the buffer views out again end to end, each 4-byte aligned
    new_bin = bytearray()
    for view, chunk in zip(gltf['bufferViews'], views):
        new_bin += b'\0' * (-len(new_bin) % 4)
        view['byteOffset'] = len(new_bin)
        view['byteLength'] = len(chunk)
        new_bin += chunk
    new_bin += b'\0' * (-len(new_bin) % 4)
    gltf['buffers'][0]['byteLength'] = len(new_bin)

    json_bytes = json.dumps(gltf, separators=(',', ':')).encode()
    json_bytes += b' ' * (-len(json_bytes) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(new_bin)
    with open(dst, 'wb') as f:
        f.write(struct.pack('<4sII', b'glTF', 2, total))
        f.write(struct.pack('<I4s', len(json_bytes), b'JSON') + json_bytes)
        f.write(struct.pack('<I4s', len(new_bin), b'BIN\0') + new_bin)
    print(f'{src}: {len(data) // 1024} KB -> {dst}: {total // 1024} KB')


def texture_indices(node):
    """every texture index a material refers to (baseColorTexture, normalTexture, extension textures...)"""
    if isinstance(node, dict):
        for key, value in node.items():
            if key.endswith('Texture') and isinstance(value, dict) and 'index' in value:
                yield value['index']
            yield from texture_indices(value)
    elif isinstance(node, list):
        for value in node:
            yield from texture_indices(value)


if __name__ == '__main__':
    main(*sys.argv[1:3])
