"""从 ok_templates 下的 XAL（x-anylabeling）标注生成 assets/images 与 coco_annotations.json。"""
import argparse
import glob
import json
import os

from ok.feature.FeatureSet import compress_copy_coco

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
SRC = os.path.join(ROOT, 'ok_templates')
TMP_COCO_NAME = 'coco_annotations.json'


def resolve(path):
    return path if os.path.isabs(path) else os.path.join(ROOT, path)


def is_xal(data):
    return (isinstance(data, dict) and 'imagePath' in data
            and isinstance(data.get('shapes'), list))


def shape_to_bbox(shape):
    pts = shape['points']
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
    return round(x1), round(y1), round(x2 - x1), round(y2 - y1)


def build_xal_coco(src_dir):
    categories = []
    cat_id_by_name = {}
    images = []
    annotations = []
    ann_id = 1
    img_id = 1
    for f in sorted(glob.glob(os.path.join(src_dir, '*.json'))):
        with open(f, encoding='utf-8') as fh:
            data = json.load(fh)
        if not is_xal(data) or not data.get('shapes'):
            continue
        images.append({
            'id': img_id,
            'file_name': os.path.basename(data['imagePath']),
            'width': data['imageWidth'],
            'height': data['imageHeight'],
        })
        for shape in data['shapes']:
            label = shape['label']
            if label not in cat_id_by_name:
                cat_id_by_name[label] = len(categories) + 1
                categories.append({'id': cat_id_by_name[label], 'name': label, 'supercategory': ''})
            x, y, w, h = shape_to_bbox(shape)
            annotations.append({
                'id': ann_id,
                'image_id': img_id,
                'category_id': cat_id_by_name[label],
                'bbox': [x, y, w, h],
                'area': w * h,
                'iscrowd': 0,
            })
            ann_id += 1
        img_id += 1
    return {'images': images, 'annotations': annotations, 'categories': categories}


def import_xal(target_dir=None):
    src_dir = os.path.abspath(SRC)
    target_dir = os.path.abspath(resolve(target_dir or 'assets'))
    tmp_coco = os.path.join(src_dir, TMP_COCO_NAME)
    coco = build_xal_coco(src_dir)
    if not coco['images']:
        raise RuntimeError(f'no x-anylabeling annotations found in {src_dir}')
    with open(tmp_coco, 'w', encoding='utf-8') as f:
        json.dump(coco, f, ensure_ascii=False, indent=2)
    try:
        compress_copy_coco(tmp_coco, target_dir, src_dir)
        print(f'packed {len(coco["images"])} source images, {len(coco["annotations"])} annotations, '
              f'{len(coco["categories"])} categories -> {target_dir}')
    finally:
        if os.path.exists(tmp_coco):
            os.remove(tmp_coco)


def main():
    parser = argparse.ArgumentParser(description=(__doc__ or '').splitlines()[0])
    parser.add_argument('--target', default='assets',
                        help='output directory, relative to repo root (default: assets)')
    args = parser.parse_args()
    import_xal(args.target)


if __name__ == '__main__':
    main()
