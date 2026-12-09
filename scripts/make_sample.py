"""Build sample_drop.zip: a messy pile of fictional files to drop into the app.

It reuses the fictional documents in tests/fixtures/customers/ but gives them unhelpful file names
and mixed formats, and adds the kinds of mess a real drop has:
a duplicate, a file type that cannot be read, an empty file, a vendor policy,
and a customer with a contract but no questionnaire.

Run:  python scripts/make_sample.py [output.zip]     (default: tests/fixtures/sample_drop.zip)
"""
import io
import pathlib
import textwrap
import sys
import zipfile

import docx

FIX = pathlib.Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def make_docx(text):
    doc = docx.Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def make_pdf(text):
    """Write a very small one-page PDF by hand, so no extra library is needed."""
    lines = []
    for line in text.splitlines():
        lines += textwrap.wrap(line, 95) or [""]
    esc = lambda s: s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    stream = "BT /F1 9 Tf 40 800 Td 12 TL\n" + "\n".join(f"({esc(l)}) Tj T*" for l in lines) + "\nET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    pdf += "".join(f"{o:010d} 00000 n \n" for o in offsets)
    pdf += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return pdf.encode("latin-1")


POLICY = """LARKSPUR INFERENCE: INCIDENT RESPONSE POLICY (SUMMARY)
SAMPLE DOCUMENT. Fictional company. Written for demonstration only.
Owner: Larkspur Trust Team. Applies to all Larkspur staff.

1. Severity. Incidents are rated SEV1 to SEV4 by the on-call security lead.
2. Customer notice. Affected customers are notified within 72 hours of confirmation,
   unless their contract sets a shorter period.
3. Review. Every SEV1 and SEV2 incident has a written review within 10 business days.
"""


def main(out=None):
    out = pathlib.Path(out or FIX / "sample_drop.zip")
    def text(customer, side):
        return (FIX / "customers" / customer / f"{side}.txt").read_text(encoding="utf-8")

    brindle = text("okapi", "contract")
    old_name = brindle.split(" and ", 1)[1].split(' ("Customer")')[0]
    brindle = brindle.replace(old_name, "Brindle Analytics LLC")

    files = {
        "signed/2026-01 addendum QP.txt": text("quillpad", "contract").encode(),
        "signed/harbor_final_v3.docx": make_docx(text("harbor", "contract")),
        "signed/MSA-security-exhibit-0412.pdf": make_pdf(text("meridian", "contract")),
        "signed/tess addendum.txt": text("tessellate", "contract").encode(),
        "signed/fennel.txt": text("fennel", "contract").encode(),
        "signed/okapi countersigned.txt": text("okapi", "contract").encode(),
        "signed/brindle addendum.txt": brindle.encode(),
        "questionnaires/SQ response 1.txt": text("quillpad", "questionnaire").encode(),
        "questionnaires/SQ response 2.pdf": make_pdf(text("harbor", "questionnaire")),
        "questionnaires/SQ response 3.docx": make_docx(text("meridian", "questionnaire")),
        "questionnaires/SQ response 4.txt": text("tessellate", "questionnaire").encode(),
        "questionnaires/SQ response 5.txt": text("fennel", "questionnaire").encode(),
        "questionnaires/SQ response 6.txt": text("okapi", "questionnaire").encode(),
        "questionnaires/copy of SQ response 1.txt": text("quillpad", "questionnaire").encode(),
        "misc/incident response policy.txt": POLICY.encode(),
        "misc/logo.png": b"\x89PNG\r\n\x1a\n not really an image",
        "misc/notes.txt": b"   \n",
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    print(f"wrote {out} ({len(files)} files)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
