'''
The test framework: pytest, pytest-cov.

We have a set of PDF files as test inputs.

For a test file foo.pdf, we convert it into a file foo.pdf.docx using pdf2docx.

To check whether this has worked as expected, we use Python package docx2pdf
(which uses Word) on Windows, or Libreoffice command line on other platforms,
to convert foo.pdf.docx into foo.pdf.docx.pdf.

We then compare foo.pdf.docx.pdf with the original foo.pdf file using opencv,
generating a similarity value.

So on Windows we require Word is installed, and on other platforms we require
that Libreoffice is installed.

If docx2pdf fails with `Object reference not set to an instance of an
object. Did not convert`, it might be necessary to follow the instructions at:

    https://stackoverflow.com/questions/24860351/object-reference-not-set-to-an-instance-of-an-object-did-not-convert

    In a Cmd window run:
        DCOMCNFG
    Then:
        Console Root > Component Services > Computers > My Computer > DCOM Config > Microsoft Word 97 - 2003 Document
    Then: Right click then properties then Identity tab and set a username and
    password.
'''

from collections import Counter
import json
from pathlib import Path
import unicodedata
from zipfile import ZipFile

from docx import Document
import os
import io
import numpy as np
import cv2 as cv
import pymupdf as fitz
from pdf2docx import Converter, parse
import subprocess
import time
import shutil
import platform
import pytest


root_path = os.path.abspath(f'{__file__}/../..')
script_path = os.path.abspath(__file__) # current script path
test_dir = os.path.dirname(script_path)
sample_path = os.path.join(test_dir, 'samples')
output_path = os.path.join(test_dir, 'outputs')


def get_page_similarity(page_a, page_b, diff_img_filename='diff.png'):
    '''Calculate page similarity index: [0, 1].'''
    # page to opencv image
    image_a = get_page_image(page_a)
    image_b = get_page_image(page_b)

    # resize if different shape
    if image_a.shape != image_b.shape:
        rows, cols = image_a.shape[:2]
        image_b = cv.resize(image_b, (cols, rows))

    # write different image
    if diff_img_filename:
        diff = cv.absdiff(image_a, image_b)
        cv.imwrite(diff_img_filename, diff)

    return get_mssism(image_a, image_b)


def get_page_image(pdf_page):
    '''Convert fitz page to opencv image.'''
    pix = pdf_page.get_pixmap(colorspace=fitz.csRGB, alpha=False)
    image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    return cv.cvtColor(image, cv.COLOR_RGB2BGR)


def get_mssism(i1, i2, kernel=(15,15)):
    '''Calculate mean Structural Similarity Index (SSIM).
    https://docs.opencv.org/4.x/d5/dc4/tutorial_video_input_psnr_ssim.html
    '''
    C1 = 6.5025
    C2 = 58.5225
    # INITS
    I1 = np.float32(i1) # cannot calculate on one byte large values
    I2 = np.float32(i2)
    I2_2 = I2 * I2 # I2^2
    I1_2 = I1 * I1 # I1^2
    I1_I2 = I1 * I2 # I1 * I2
    # END INITS
    # PRELIMINARY COMPUTING
    mu1 = cv.GaussianBlur(I1, kernel, 1.5)
    mu2 = cv.GaussianBlur(I2, kernel, 1.5)
    mu1_2 = mu1 * mu1
    mu2_2 = mu2 * mu2
    mu1_mu2 = mu1 * mu2
    sigma1_2 = cv.GaussianBlur(I1_2, kernel, 1.5)
    sigma1_2 -= mu1_2
    sigma2_2 = cv.GaussianBlur(I2_2, kernel, 1.5)
    sigma2_2 -= mu2_2
    sigma12 = cv.GaussianBlur(I1_I2, kernel, 1.5)
    sigma12 -= mu1_mu2
    t1 = 2 * mu1_mu2 + C1
    t2 = 2 * sigma12 + C2
    t3 = t1 * t2                    # t3 = ((2*mu1_mu2 + C1).*(2*sigma12 + C2))
    t1 = mu1_2 + mu2_2 + C1
    t2 = sigma1_2 + sigma2_2 + C2
    t1 = t1 * t2                    # t1 =((mu1_2 + mu2_2 + C1).*(sigma1_2 + sigma2_2 + C2))
    ssim_map = cv.divide(t3, t1)    # ssim_map =  t3./t1;
    mssim = cv.mean(ssim_map)       # mssim = average of ssim map
    return np.mean(mssim[0:3])


def document_to(in_, out):
    if platform.system() == 'Windows':
        subprocess.run(['docx2pdf', in_, out], check=True, timeout=90)
    else:
        libreoffice_to(in_, out)


def libreoffice_to(in_, out):
    '''Converts file to pdf using libreoffice. Returns generated path
    f'{in_}.pdf'.'''
    # Libreoffice does not allow direct specification of the output path and
    # goes wrong wtih paths with multiple '.' characters, so we work on a
    # temporary. Also it does not return non-zero if it fails so we check
    # mtime.
    #print(f'{in_=} {out=}')
    assert os.path.isfile(in_)
    in_root, in_ext = os.path.splitext(in_)
    _, out_ext = os.path.splitext(out)
    out_dir = os.path.dirname(out)
    temp = f'{out_dir}/_temp_libreoffice_to'
    in2 = f'{temp}{in_ext}'
    out2 = f'{temp}{out_ext}'
    shutil.copy2(in_, in2)
    try:
        t = time.time()
        #print(f'{in_=} {in2=} {in_ext=}')
        binary = shutil.which('libreoffice') or shutil.which('soffice')
        if not binary and platform.system() == 'Darwin':
            binary = '/Applications/LibreOffice.app/Contents/MacOS/soffice'
        subprocess.run([binary or 'libreoffice', '--headless',
                        '-env:UserInstallation=' + (Path(out_dir) / 'profile').as_uri(), '--convert-to', out_ext[1:],
                        '--outdir', out_dir, in2], check=True, timeout=90)
        os.rename(out2, out)
        t_out = os.path.getmtime(out)
        assert t_out >= t, f'libreoffice failed to update/create {out=}'
    finally:
        os.remove(in2)
        if os.path.isfile(out2):
            os.remove(out2)


def character_counts(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return Counter(c for c in normalized if c.isalnum())


def compare_pdf(original, rendered, *, page_floor, descriptions=None):
    """Check pagination and individual pages before averaging the document."""
    with fitz.open(original) as source, fitz.open(rendered) as result:
        assert len(result) == len(source), f"Expected {len(source)} pages, got {len(result)}"
        scores = []
        for before, after in zip(source, result):
            page = before.number + 1
            diff = f"{rendered}.diff.{page}.png"
            score = get_page_similarity(before, after, diff)
            print(f"Page {page} SSIM {score:.4f}")
            assert score >= page_floor, f"Page {page} SSIM {score:.4f} below {page_floor}"
            scores.append(score)

            # A high average image score can hide clipped table cells or
            # missing captions. Ignore whitespace, case and word wrapping.
            if len(source) > 1:
                expected = character_counts(before.get_text())
                if expected:
                    alt = (descriptions or {}).get(page, "")
                    actual = character_counts(after.get_text() + alt)
                    recall = sum((expected & actual).values()) / sum(expected.values())
                    assert recall >= 0.95, f"Page {page} retained {recall:.1%} of characters"
        return sum(scores) / len(scores)


class TestConversion:
    '''Test the converting process.'''

    def setup_method(self):
        '''create output path if not exist.'''
        if not os.path.exists(output_path): os.mkdir(output_path)


    def convert(self, filename):
        '''Convert PDF file from sample path to output path.'''
        source_pdf_file = os.path.join(sample_path, f'{filename}.pdf')
        docx_file = os.path.join(output_path, f'{filename}.docx')
        c = Converter(source_pdf_file)
        c.convert(docx_file)
        c.close()

    def convert_by_io_stream(self, filename):
        '''Convert PDF file from sample path to output path.'''
        source_pdf_file = os.path.join(sample_path, f'{filename}.pdf')
        with open(source_pdf_file, 'rb') as f: in_stream = f.read()

        c = Converter(stream=in_stream)
        out_stream = io.BytesIO()
        c.convert(out_stream)
        c.close()

        docx_file = os.path.join(output_path, f'{filename}.docx')
        with open(docx_file, 'wb') as f: f.write(out_stream.getvalue())


    # ------------------------------------------
    # table contents
    # ------------------------------------------
    def test_extracting_table(self):
        '''test extracting contents from table.'''
        filename = 'demo-table'
        pdf_file = os.path.join(sample_path, f'{filename}.pdf')
        tables = Converter(pdf_file).extract_tables(end=1)
        print(tables)

        # compare the last table
        table = [[col.strip() if col else col for col in row] for row in tables[-1]]
        sample = [
            ['Input', None, None, None, None, None],
            ['Description A', 'mm', '30.34', '35.30', '19.30', '80.21'],
            ['Description B', '1.00', '5.95', '6.16', '16.48', '48.81'],
            ['Description C', '1.00', '0.98', '0.94', '1.03', '0.32'],
            ['Description D', 'kg', '0.84', '0.53', '0.52', '0.33'],
            ['Description E', '1.00', '0.15', None, None, None],
            ['Description F', '1.00', '0.86', '0.37', '0.78', '0.01']
        ]
        assert table==sample
    
    # ------------------------------------------
    # extract tables with empty/none cells
    # ------------------------------------------
    def test_extract_tables_empty_cell(self):
        '''Test extracting tables from demo-table-empty-cell.pdf (no crash, returns list).'''
        # Test that extract_tables() handles tables with empty cells correctly.
        filename = 'demo-table-empty-cell'
        pdf_file = os.path.join(sample_path, f'{filename}.pdf')
        cv = Converter(pdf_file)
        tables = cv.extract_tables()
        cv.close()
        assert isinstance(tables, list), 'extract_tables() should return a list'
        # At least one table expected from this sample
        assert len(tables) >= 1, f'expected at least 1 table, got {len(tables)}'


    # ------------------------------------------
    # command line arguments
    # ------------------------------------------
    def test_multi_pages(self):
        '''test converting pdf with multi-pages.'''
        filename = 'demo'
        pdf_file = os.path.join(sample_path, f'{filename}.pdf')
        docx_file = os.path.join(output_path, f'{filename}.docx')
        parse(pdf_file, docx_file, start=1, end=5)

        # check file
        assert os.path.isfile(docx_file)

    # ------------------------------------------
    # rotated images (issue 346)
    # ------------------------------------------
    def test_rotated_images(self):
        '''Test converting PDF with rotated images (issue 346).'''
        filename = 'demo-issue-346'
        self.convert(filename)
        docx_file = os.path.join(output_path, f'{filename}.docx')
        assert os.path.isfile(docx_file), f'Expected output file: {docx_file}'
        assert os.path.getsize(docx_file) > 0, 'Output docx should not be empty'
    
    # ------------------------------------------
    # non-grayscale/non-RGB images (issue 340)
    # ------------------------------------------
    def test_non_grayscale_non_rgb_images(self):
        '''Test converting PDFs with rotated images and non-RGB colorspace (CMYK, alpha).

        Covers: per-image rotation, pixmap tobytes() for non-grayscale/non-RGB.
        '''
        filenames = [
            'demo-issue-340'
        ]
        for filename in filenames:
            pdf_file = os.path.join(sample_path, f'{filename}.pdf')
            if not os.path.isfile(pdf_file):
                continue
            docx_file = os.path.join(output_path, f'{filename}.docx')
            parse(pdf_file, docx_file, start=0, end=None)
            assert os.path.isfile(docx_file), f'Expected output {docx_file}'


# We make a separate pytest test for each sample file.

g_paths = sorted(
    str(path.relative_to(root_path))
    for path in Path(sample_path).iterdir()
    if path.suffix in {".pdf", ".docx"} and not path.name.startswith("~$")
)

# These compact examples exercise the public controls for different
# replacement font widths in LibreOffice.
render_settings = {
    "demo-issue-340.pdf": dict(text_scale=0.98, page_margin_factor_bottom=0.1),
    "demo-whisper_2_3.pdf": dict(text_scale=0.98, page_margin_factor_bottom=0.1),
    "demo-section.pdf": dict(text_scale=0.95, page_margin_factor_bottom=0.1),
    "demo-image.pdf": dict(text_scale=0.98, page_margin_factor_bottom=0.1),
    # NSimSun's half-width Latin glyphs are 0.5 em vs 0.6 em in the fallback.
    "demo-table-align-borders.pdf": dict(text_scale=0.82),
}

# Do not let a good average hide a page regression in a long document.
page_floors = {
    "demo.pdf": 0.37,
    "demo-issue-340.pdf": 0.36,
    # Image-only slides render with page-relative anchors. LibreOffice
    # on macOS and Ubuntu reached 0.95 mean, 0.81 on the lowest page.
    "demo-issue-346.pdf": 0.48 if platform.system() == "Windows" else 0.75,
    "demo-table-empty-cell.pdf": 0.53,
    "demo-whisper_2_3.pdf": 0.37,
}


def check_saved_layout(pdf, docx, settings):
    """Verify that JSON restoration preserves all Word parts and media."""
    with Converter(pdf) as source:
        source.convert(docx, raw_exceptions=True, **settings)
        layout = json.dumps(source.store())

    data = json.loads(layout)
    output = io.BytesIO()
    with Converter(pdf) as restored:
        restored.restore(data)
        restored.make_docx(output, raw_exceptions=True)
    if json.dumps(data) != layout:
        pytest.fail("Reading the saved layout mutated the input data")

    with ZipFile(docx) as before, ZipFile(output) as after:
        assert sorted(before.namelist()) == sorted(after.namelist())
        for name in before.namelist():
            # ZIP timestamps and document properties can depend on the clock.
            if not name.startswith("word/"):
                continue
            expected = before.read(name)
            actual = after.read(name)
            if expected != actual:
                offset = next(
                    (i for i, pair in enumerate(zip(expected, actual)) if pair[0] != pair[1]),
                    min(len(expected), len(actual)),
                )
                pytest.fail(f"Restoring {Path(pdf).name} changed {name} at byte {offset}")


@pytest.mark.visual
@pytest.mark.parametrize('path', g_paths)
def test_one(path, tmp_path):
    '''Check the quality of converted docx.
    '''
    
    # Where there are two values, they are (sidx_required_word,
    # sidx_required_libreoffice).
    #
    docx_to_sidx_required = {
        'demo.pdf': 0.48,
        'demo-issue-340.pdf': 0.50,
        'demo-issue-346.pdf': (0.66, 0.90),
        'demo-table-empty-cell.pdf': 0.69,
        'demo-whisper_2_3.pdf': 0.55,
        'demo-image-colorspace.pdf': 0.80,
        'demo-image-floating.pdf': 0.90,
        'demo-table-weird.pdf': 0.90,
        'demo-text-vertical.pdf': 0.86,
        'demo-blank.pdf': 1.0,
        'demo-image-vector-graphic.pdf': (0.89, 0.68),
        'demo-image.pdf': 0.90,
        'demo-image-rotation.pdf': (0.90, 0.82),
        'demo-image-overlap.pdf': (0.90, 0.70),
        'demo-path-transformation.pdf': (0.89, 0.60),
        'demo-section-spacing.pdf': (0.90, 0.86),
        'demo-section.pdf': (0.70, 0.45),
        'demo-table-align-borders.pdf': 0.49,
        'demo-table-border-style.pdf': (0.90, 0.89),
        'demo-table-bottom.pdf': 0.90,
        'demo-table-close-underline.pdf': (0.57, 0.49),
        'demo-table-lattice-one-cell.pdf': (0.79, 0.75),
        'demo-table-lattice.pdf': (0.75, 0.59),
        'demo-table-nested.pdf': 0.84,
        'demo-table-shading-highlight.pdf': (0.55, 0.45),
        'demo-table-shading.pdf': (0.80, 0.60),
        'demo-table-stream.pdf': 0.55,
        'demo-table.pdf': (0.90, 0.75),
        'demo-text-alignment.pdf': (0.90, 0.86),
        'demo-text-scaling.pdf': (0.80, 0.65),
        'demo-text-unnamed-fonts.pdf': (0.80, 0.77),
        'demo-text-hidden.pdf': 0.90,
        'demo-text.pdf': 0.80,
        'pdf2docx-lists-bullets3.docx': (0.98, 0.99),
    }

    print(f'# Looking at: {path}')
    path = shutil.copy2(os.path.join(root_path, path), str(tmp_path))
    path_leaf = os.path.basename(path)
    _, ext = os.path.splitext(path)
    if ext == '.docx':
        pdf = f'{path}.pdf'
        document_to(path, pdf)
    else:
        pdf = path
    docx2 = f'{pdf}.docx'
    settings = render_settings.get(path_leaf, {}) if platform.system() != "Windows" else {}
    check_saved_layout(pdf, docx2, settings)
    assert os.path.isfile(docx2)
    pdf2 = f'{docx2}.pdf'
    document_to(docx2, pdf2)

    required = docx_to_sidx_required[path_leaf]
    if isinstance(required, tuple):
        word, libreoffice = required
        required = word if platform.system() == "Windows" else libreoffice

    descriptions = {}
    if path_leaf == "demo-whisper_2_3.pdf":
        # The dense chart is intentionally a picture. Its labels are
        # accessible in the Word drawing description, absent in PDF text.
        alt, = Document(docx2).element.body.xpath(".//wp:docPr/@descr")
        assert "Hours of audio" in alt
        descriptions[27] = alt

    score = compare_pdf(pdf, pdf2, page_floor=page_floors.get(path_leaf, required),
                        descriptions=descriptions)
    assert score >= required, f"{path_leaf} mean SSIM {score:.4f} below {required}"
