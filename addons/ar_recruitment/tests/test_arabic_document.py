"""The image can still produce an Arabic document that keeps its letters.

WHY THIS TEST EXISTS
====================
deploy/Dockerfile installs LibreOffice, Noto Naskh Arabic and poppler-utils, and explains at
length why: wkhtmltopdf ships with the odoo image, is what QWeb reports use, and renders Arabic
that LOOKS right and is quietly wrong. Measured on this server, the same offer letter came back
out of wkhtmltopdf's PDF as

    الراتب الأساسي -> الراتب ا ساسي lam-alef dropped
    ثلاثة أشهر -> ﺛ ﺛﺔ أﺷﻬﺮ letters lost

with every word turned into spaced Arabic Presentation Forms, so the document could not be
searched or copied either. A salary letter that silently loses characters is not a formatting
problem, and an offer letter is the document this project is about to start generating.

That Dockerfile says the check "is part of the test suite rather than something done once by
hand". It was not -- nothing in this repository referenced LibreOffice at all. This is that
check, so the claim is now true.

Inside the image it never skips: the Dockerfile guarantees these binaries, and a check that
quietly passes on a machine missing the very thing it verifies is the shape of guarantee this
project keeps finding broken. The image is recognised by RETAIL_LIBREOFFICE_HOME, which the
same Dockerfile sets. Anywhere else -- GitHub's runner, a laptop -- a missing tool skips, and
says which: refusing to run there kept the whole module out of CI.
"""
import os
import shutil
import subprocess
import tempfile
import unicodedata

from odoo.tests import TransactionCase, tagged

# The three strings from the Dockerfile's own measurement, kept identical on purpose: if the
# rendering regresses, it should fail on the exact text that proved it the first time.
#   lam-alef ligature, a broken-plural with hamza, and the definite article before alef.
SAMPLE_LINES = [
    "الراتب الأساسي",
    "ثلاثة أشهر",
    "الاختبار",
]

# Bidi control characters a correct renderer may legitimately add around a right-to-left run.
# They carry no letters, so they are stripped before comparing rather than treated as damage.
BIDI_MARKS = '\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069'


TOOLS = ('soffice', 'pdftotext')


@tagged('post_install', '-at_install')
class TestArabicDocumentRendering(TransactionCase):

    def setUp(self):
        super().setUp()
        missing = [tool for tool in TOOLS if not shutil.which(tool)]
        if missing and not os.environ.get('RETAIL_LIBREOFFICE_HOME'):
            self.skipTest("not the production image, and %s is not installed here"
                          % ', '.join(missing))

    def _normalise(self, text):
        """Compare letters, not presentation.

        NFKC folds Arabic Presentation Forms back to the letters they were made from, which is
        exactly what must NOT be needed for a good renderer -- but doing it here means a failure
        can only mean characters were actually LOST, never merely reshaped. It makes the test
        strictly harder to pass by accident.
        """
        stripped = ''.join(c for c in text if c not in BIDI_MARKS)
        return unicodedata.normalize('NFKC', stripped).replace(' ', '')

    def test_the_arabic_toolchain_is_present_in_the_image(self):
        for binary in TOOLS:
            self.assertTrue(
                shutil.which(binary),
                f"{binary} is missing from the image. deploy/Dockerfile installs it because "
                f"Arabic documents cannot be produced or verified without it; if it is gone, the "
                f"image was not built from that Dockerfile.")

        fonts = subprocess.run(['fc-list'], capture_output=True, text=True, timeout=60).stdout
        self.assertIn(
            'naskh', fonts.lower(),
            "Noto Naskh Arabic is missing. Arabic then falls back to DejaVu Sans, which has the "
            "coverage but not the shaping, and the letters are lost in the PDF.")

    def test_an_arabic_document_survives_the_round_trip_to_pdf_and_back(self):
        """Render the sample through LibreOffice, then read it back out of the finished PDF.

        Reading it back is the whole test. A PDF that merely opens proves nothing -- the failure
        being guarded against produced a PDF that opened and looked plausible.
        """
        html = (
            '<html><head><meta charset="utf-8"></head>'
            '<body style="font-family:\'Noto Naskh Arabic\';">'
            + ''.join('<p dir="rtl">%s</p>' % line for line in SAMPLE_LINES)
            + '</body></html>'
        )

        with tempfile.TemporaryDirectory() as workdir:
            source = os.path.join(workdir, 'sample.html')
            with open(source, 'w', encoding='utf-8') as handle:
                handle.write(html)

            environment = dict(os.environ)
            # LibreOffice writes a profile on first run and refuses to start headless without a
            # writable HOME. The image sets this to a dedicated directory precisely so the profile
            # does not land in the odoo data volume and become untracked state.
            environment['HOME'] = environment.get(
                'RETAIL_LIBREOFFICE_HOME', environment.get('HOME', workdir))

            result = subprocess.run(
                ['soffice', '--headless', '--convert-to', 'pdf', '--outdir', workdir, source],
                capture_output=True, text=True, timeout=180, env=environment, cwd=workdir)

            produced = os.path.join(workdir, 'sample.pdf')
            self.assertTrue(
                os.path.exists(produced),
                f"LibreOffice produced no PDF.\nstdout: {result.stdout}\nstderr: {result.stderr}")

            extracted = subprocess.run(
                ['pdftotext', produced, '-'], capture_output=True, text=True, timeout=120).stdout

        for line in SAMPLE_LINES:
            self.assertIn(
                self._normalise(line), self._normalise(extracted),
                f"{line!r} did not survive the round trip into the PDF and back out. This is the "
                f"failure deploy/Dockerfile was written to prevent: the document still opens and "
                f"still looks plausible, and characters are missing from it.\n"
                f"Read back: {extracted!r}")
