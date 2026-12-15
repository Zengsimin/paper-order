"""Offline Docling enrichment with source coordinates and native cross-checks."""
import argparse
import hashlib
import json
import math
import os
import re
import sys
from importlib.metadata import version
from pathlib import Path

def coordinates(box, height):
    if not box:
        return None
    left, top, right, bottom = (box[key] for key in ('l', 't', 'r', 'b'))
    if box.get('coord_origin') == 'BOTTOMLEFT':
        top, bottom = height - top, height - bottom
    if not all(math.isfinite(x) for x in (left, top, right, bottom)):
        return None
    if left >= right or top >= bottom:
        return None
    return [round(x, 2) for x in (left, top, right, bottom)]

def matching_lines(box, page):
    if not page or page.get('rotation') not in (None, 0):
        return []
    left, top, right, bottom = box
    return [line['id'] for line in page['lines']
            if left <= (line['bbox'][0] + line['bbox'][2])/2 <= right
            and top <= (line['bbox'][1] + line['bbox'][3])/2 <= bottom]

NUMBER = re.compile(r'(?<!\w)[+−-]?\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?%?')

def numbers(text):
    return sorted(token.replace('−','-') for token in NUMBER.findall(text))

def normalize(document, root, first, last):
    items = []
    for kind, records in [('table', document['tables']), ('formula', document['texts'])]:
        for record in records:
            if kind == 'formula' and record.get('label') != 'formula':
                continue
            for prov in record.get('prov', []):
                n = prov['page_no']
                if not first <= n <= last:
                    continue
                size = document['pages'][str(n)]['size']
                bbox = coordinates(prov['bbox'], size['height'])
                if not bbox:
                    continue
                path = root / f'p{n}.json'
                page = json.loads(path.read_text()) if path.is_file() else None
                if page and (abs(page['width']-size['width']) > 2 or abs(page['height']-size['height']) > 2):
                    page = None
                item = dict(kind=kind, reference=record['self_ref'], page=n, bbox=bbox,
                            native_lines=matching_lines(bbox,page), status='needs_visual_review')
                native_text={line['id']:line['text'] for line in page['lines']} if page else {}
                if kind == 'table':
                    data = record['data']
                    item.update(rows=data['num_rows'], cols=data['num_cols'], cells=[])
                    for c in data['table_cells']:
                        row, col = c['start_row_offset_idx'], c['start_col_offset_idx']
                        end_row, end_col = c['end_row_offset_idx'], c['end_col_offset_idx']
                        if 0 <= row < end_row <= item['rows'] and 0 <= col < end_col <= item['cols']:
                            cell_box = coordinates(c.get('bbox'), size['height'])
                            links = matching_lines(cell_box,page) if cell_box else []
                            text_numbers = numbers(c['text'])
                            source_numbers = numbers(' '.join(native_text[key] for key in links))
                            numeric_check = ('match' if text_numbers == source_numbers else 'review') if links else 'no_native_link'
                            item['cells'].append(dict(row=row+1, col=col+1, rowspan=end_row-row,
                                                     colspan=end_col-col, text=c['text'],
                                                     column_header=c.get('column_header',False),
                                                     row_header=c.get('row_header',False), bbox=cell_box,
                                                     native_lines=links, numeric_check=numeric_check))
                else:
                    if not record.get('text','').strip():
                        continue
                    item.update(latex_candidate=record['text'], original=record.get('orig'))
                items.append(item)
    return items

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf',type=Path)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--first',type=int,required=True)
    parser.add_argument('--last',type=int,required=True)
    parser.add_argument('--models',type=Path,required=True)
    parser.add_argument('--seconds',type=float,default=100)
    args=parser.parse_args()
    if not args.models.is_dir():
        parser.error('Use an existing offline Docling model directory')
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    index=json.loads((args.directory/'index.json').read_text())
    with args.pdf.open('rb') as stream:
        digest=hashlib.sha256()
        for chunk in iter(lambda:stream.read(1<<20),b''):
            digest.update(chunk)
    if index['sha256']!=digest.hexdigest():
        parser.error('The native index belongs to a different PDF')
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption
    options=PdfPipelineOptions(artifacts_path=args.models, do_ocr=False, do_table_structure=True,
                               do_formula_enrichment=True, document_timeout=args.seconds,
                               enable_remote_services=False)
    options.table_structure_options.mode=TableFormerMode.ACCURATE
    options.table_structure_options.do_cell_matching=True
    converter=DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    result=converter.convert(args.pdf,page_range=(args.first,args.last),raises_on_error=False)
    items=normalize(result.document.export_to_dict(),args.directory,args.first,args.last)
    report=dict(engine='docling',version=version('docling'),source_sha256=digest.hexdigest(),
                status=result.status.value, first=args.first,last=args.last,items=items,
                errors=[e.error_message for e in result.errors])
    output=args.directory/f'docling-{args.first}-{args.last}.json'
    tmp=output.with_suffix('.tmp')
    tmp.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')
    tmp.replace(output)
    print(json.dumps(dict(file=output.name,status=report['status'],tables=sum(i['kind']=='table' for i in items),
                          formulas=sum(i['kind']=='formula' for i in items))))
    return 0 if result.status.value in ('success','partial_success') else 1

if __name__=='__main__':
    sys.exit(main())
