# Odoo 19 plus the toolchain this project needs to produce a correct Arabic PDF.
#
# WHY THIS FILE EXISTS AT ALL
# The stack ran on the stock odoo:19 image, and everything below used to be installed by hand
# inside the running container. That was recorded at the time as a thing that would vanish, and it
# did: on 2026-08-31 the container had DejaVu Sans as its only Arabic font, no poppler, and no
# LibreOffice, because the container had been recreated since. Anything a deployment needs has to
# be in the image, or it is a note somebody has to remember.
#
# WHY LIBREOFFICE AND NOT WKHTMLTOPDF
# wkhtmltopdf ships with the image and is what Odoo uses for QWeb reports. It renders Arabic that
# LOOKS right and is quietly wrong. Measured on this server, rendering the same offer letter and
# reading the text back out of the finished PDF with pdftotext:
#
#     الراتب الأساسي   ->  الراتب ا ساسي      lam-alef dropped
#     ثلاثة أشهر        ->  ﺛ ﺛﺔ أﺷﻬﺮ           letters lost
#     الاختبار          ->  ا ﺧﺘﺒﺎر             letters lost
#
# and every word came back as spaced Arabic Presentation Forms rather than the letters that went
# in, so the document could not be searched or copied. LibreOffice returned all six lines byte for
# byte. A salary letter that silently loses characters is not a formatting problem.
#
# poppler-utils is here for the same reason: it is what proves the above, and the check is part of
# the test suite rather than something done once by hand.
FROM odoo:19

USER root

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        # Noto Naskh Arabic is the document face; the others come in the same package and cost
        # nothing. Without them Arabic falls back to DejaVu Sans, which has the coverage but not
        # the shaping, and the result is the failure described above.
        fonts-noto-core \
        # Renders the Arabic correctly, unlike the wkhtmltopdf already in this image.
        libreoffice-writer \
        # pdftotext: reads the finished PDF back so the Arabic can be VERIFIED rather than assumed.
        poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -f

# pdfminer.six, for the competitors' price lists sent as PDF (retail_smart_sales,
# models/core/price_file.py). From pip, pinned, and not the distribution's python3-pdfminer: that
# is 20231228, from before CVE-2025-64512 (a crafted PDF had pdfminer unpickle a file of its
# choosing) was fixed in 20251107 and its follow-ups in 20251230. --no-deps keeps the image's own
# cryptography and charset-normalizer, which Odoo's pyOpenSSL is built against: pip's newer
# cryptography broke pyOpenSSL on a laptop the same day (2026-10-21).
RUN pip3 install --no-cache-dir --no-deps --break-system-packages pdfminer.six==20260107

# LibreOffice writes a profile on first run and refuses to start headless without a writable HOME.
# The odoo user's home is /var/lib/odoo, which is a volume, so a dedicated directory is used
# instead: a profile inside the volume would survive rebuilds and is one more piece of state
# nobody is tracking.
RUN mkdir -p /var/lib/libreoffice-profile && chown odoo:odoo /var/lib/libreoffice-profile
ENV RETAIL_LIBREOFFICE_HOME=/var/lib/libreoffice-profile

USER odoo
