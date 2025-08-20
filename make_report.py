#!/usr/bin/env python3
from pathlib import Path
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

REPORTS = Path("reports")

def main():
    pngs = sorted(REPORTS.glob("*.png"))
    if not pngs:
        print("No PNGs found in reports/. Run analyze_logs.py first.")
        return
    out = REPORTS / "bundle_report.pdf"
    with PdfPages(out) as pdf:
        for p in pngs:
            img = plt.imread(p)
            plt.figure()
            plt.imshow(img)
            plt.axis("off")
            plt.title(p.name)
            pdf.savefig(bbox_inches="tight")
            plt.close()
    print("Wrote:", out)

if __name__ == "__main__":
    main()
