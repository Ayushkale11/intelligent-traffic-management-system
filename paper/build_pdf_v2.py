"""
Build IEEEtran-styled two-column PDF (`paper/main.pdf`) directly from the
revised `paper/main.tex`, `paper/references.bib`, and `research_results_v2/figures/*.png`
using headless Chrome (since latexmk/pdflatex are not installed on this host).
"""

import html
import os
import re
import shutil
import subprocess
import sys

PAPER_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(PAPER_DIR)
FIG_DIR = os.path.join(ROOT_DIR, "research_results_v2", "figures")
TEX_PATH = os.path.join(PAPER_DIR, "main.tex")
BIB_PATH = os.path.join(PAPER_DIR, "references.bib")
HTML_PATH = os.path.join(PAPER_DIR, "main.html")
PDF_PATH = os.path.join(PAPER_DIR, "main.pdf")
COPY_PDF_PATH = os.path.join(ROOT_DIR, "paper_revision_v2", "main.pdf")


def parse_bib(path):
    raw = open(path, encoding="utf-8").read()
    entries = {}
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.*?)\n\}", raw, flags=re.S):
        key, body = m.group(2).strip(), m.group(3)
        fields = {}
        for fm in re.finditer(r"(\w+)\s*=\s*\{(.*?)\}\s*,?(?=\n\s*\w+\s*=|\s*$)", body, flags=re.S):
            k = fm.group(1).lower()
            v = re.sub(r"\s+", " ", fm.group(2)).strip()
            v = v.replace("{", "").replace("}", "").replace("---", "—").replace("--", "–")
            v = v.replace("\\url", "").replace("\\&", "&")
            fields[k] = v
        author = fields.get("author", fields.get("organization", "")).replace(" and ", ", ")
        title = fields.get("title", "")
        year = fields.get("year", "")
        parts = []
        if "journal" in fields:
            parts.append(f"<i>{html.escape(fields['journal'])}</i>")
        elif "booktitle" in fields:
            parts.append(f"in <i>{html.escape(fields['booktitle'])}</i>")
        elif "institution" in fields:
            parts.append(html.escape(fields["institution"]))
            if "number" in fields:
                parts.append(html.escape(fields["number"]))
        if "volume" in fields:
            parts.append(f"vol. {html.escape(fields['volume'])}")
        if "number" in fields and "institution" not in fields:
            parts.append(f"no. {html.escape(fields['number'])}")
        if "pages" in fields:
            parts.append(f"pp. {html.escape(fields['pages'])}")
        if year:
            parts.append(html.escape(year))
        s = f"{html.escape(author)}, “{html.escape(title)},” " + ", ".join(parts) + "."
        if "note" in fields and "http" in fields["note"]:
            u = re.search(r"https?://[^\s,)]+", fields["note"])
            if u:
                s += f' Available: <a href="{html.escape(u.group(0))}">{html.escape(u.group(0))}</a>'
        entries[key] = s
    return entries


def tex_inline(s, cite_map, ref_map):
    s = re.sub(r"(?<!\\)%.*$", "", s, flags=re.M)
    s = s.replace("\\,", "&thinsp;").replace("\\&", "&amp;").replace("---", "—").replace("--", "–")
    s = s.replace("\\sim", "~").replace("\\times", "×").replace("\\rightarrow", "→").replace("\\ge", "≥").replace("\\le", "≤").replace("\\in", "∈").replace("\\mu", "μ").replace("\\sigma", "σ").replace("\\Delta", "Δ").replace("\\lambda", "λ").replace("\\infty", "∞").replace("\\pm", "±").replace("\\minus", "−")
    s = s.replace("\\_", "_").replace("\\%", "%")
    s = re.sub(r"\\emph\{([^{}]*)\}", r"<i>\1</i>", s)
    s = re.sub(r"\\textbf\{([^{}]*)\}", r"<b>\1</b>", s)
    s = re.sub(r"\\texttt\{([^{}]*)\}", r"<code>\1</code>", s)
    s = re.sub(r"\\textsc\{([^{}]*)\}", r'<span class="sc">\1</span>', s)
    s = re.sub(r"\\mathrm\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\text\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"~?\\ref\{([^}]+)\}", lambda m: "&nbsp;" + str(ref_map.get(m.group(1), "?")), s)
    def _cite(m):
        nums = []
        for k in [x.strip() for x in m.group(1).split(",")]:
            if k not in cite_map:
                cite_map[k] = len(cite_map) + 1
            nums.append(str(cite_map[k]))
        return "[" + "], [".join(nums) + "]"
    s = re.sub(r"~?\\cite\{([^}]+)\}", _cite, s)
    s = s.replace("$-$", "−").replace("$", "").replace("\\!", "").replace("^", "")
    s = s.replace("CO_2", "CO<sub>2</sub>").replace("NO_x", "NO<sub>x</sub>")
    s = s.replace("H_i", "<i>H<sub>i</sub></i>").replace("H_{i-1}", "<i>H<sub>i−1</sub></i>")
    s = s.replace("t_i", "<i>t<sub>i</sub></i>").replace("p_i", "<i>p<sub>i</sub></i>")
    s = s.replace("G_i", "<i>G<sub>i</sub></i>").replace("Y_i", "<i>Y<sub>i</sub></i>")
    s = s.replace("m_i", "<i>m<sub>i</sub></i>").replace("mmu_i", "mmu<sub><i>i</i></sub>")
    return s.strip()


def main():
    raw_tex = open(TEX_PATH, encoding="utf-8").read()
    # Strip comments line-by-line
    tex = "\n".join(line for line in raw_tex.splitlines() if not line.lstrip().startswith("%"))
    bib = parse_bib(BIB_PATH)

    title = re.search(r"\\title\{(.*?)\}", tex, re.S).group(1).strip()
    abstract_raw = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", tex, re.S).group(1).strip()
    kw_raw = re.search(r"\\begin\{IEEEkeywords\}(.*?)\\end\{IEEEkeywords\}", tex, re.S).group(1).strip()
    body = tex.split("\\end{IEEEkeywords}", 1)[1].split("\\bibliographystyle", 1)[0]

    # Pre-number tables, figures, equations in order
    ref_map = {}
    t_cnt = f_cnt = e_cnt = 0
    for m in re.finditer(r"\\label\{([^}]+)\}", body):
        lbl = m.group(1)
        if lbl.startswith("tab:"):
            t_cnt += 1; ref_map[lbl] = t_cnt
        elif lbl.startswith("fig:"):
            f_cnt += 1; ref_map[lbl] = f_cnt
        elif lbl.startswith("eq:"):
            e_cnt += 1; ref_map[lbl] = e_cnt
        elif lbl.startswith("sec:"):
            ref_map[lbl] = "III-C"

    cite_map = {}
    abstract_html = tex_inline(abstract_raw, cite_map, ref_map)
    kw_html = tex_inline(kw_raw, cite_map, ref_map)

    # Convert body blocks cleanly
    out_parts = []
    sec_num = 0
    sub_num = 0
    # Split on tables, figures, equations, sections
    token_re = re.compile(
        r"(\\begin\{table\}.*?\\end\{table\}|\\begin\{figure\*\}.*?\\end\{figure\*\}|\\begin\{equation\}.*?\\end\{equation\}|\\begin\{enumerate\}.*?\\end\{enumerate\}|\\begin\{itemize\}.*?\\end\{itemize\}|\\section\*?\{[^}]*\}|\\subsection\*?\{[^}]*\})",
        re.S,
    )
    eq_i = tab_i = fig_i = 0
    for chunk in token_re.split(body):
        c = chunk.strip()
        if not c:
            continue
        if c.startswith("\\section*"):
            t = re.search(r"\{(.*)\}", c, re.S).group(1)
            out_parts.append(f"<h2>{html.escape(t)}</h2>")
        elif c.startswith("\\section"):
            sec_num += 1; sub_num = 0
            t = re.search(r"\{(.*)\}", c, re.S).group(1)
            roman = ["I","II","III","IV","V","VI","VII","VIII"][sec_num - 1]
            out_parts.append(f"<h2>{roman}. {tex_inline(t, cite_map, ref_map)}</h2>")
        elif c.startswith("\\subsection*"):
            t = re.search(r"\{(.*)\}", c, re.S).group(1)
            out_parts.append(f"<h3>{tex_inline(t, cite_map, ref_map)}</h3>")
        elif c.startswith("\\subsection"):
            sub_num += 1
            t = re.search(r"\{(.*)\}", c, re.S).group(1)
            letter = chr(64 + sub_num)
            out_parts.append(f"<h3>{letter}. {tex_inline(t, cite_map, ref_map)}</h3>")
        elif c.startswith("\\begin{equation}"):
            eq_i += 1
            eq = re.search(r"\\begin\{equation\}(.*?)\\end\{equation\}", c, re.S).group(1)
            eq = re.sub(r"\\label\{[^}]*\}", "", eq).strip()
            out_parts.append(f'<div class="eq"><span>{tex_inline(eq, cite_map, ref_map)}</span><span class="eqn">({eq_i})</span></div>')
        elif c.startswith("\\begin{table}"):
            tab_i += 1
            cap = re.search(r"\\caption\{(.*?)\}\s*\\label", c, re.S).group(1)
            rows_raw = re.search(r"\\begin\{tabular\}\{[^}]*\}(.*?)\\end\{tabular\}", c, re.S).group(1)
            rows_raw = rows_raw.replace("\\toprule", "").replace("\\midrule", "").replace("\\bottomrule", "")
            tr_html = []
            for ri, line in enumerate([r.strip() for r in rows_raw.split("\\\\") if r.strip()]):
                tag = "th" if ri == 0 else "td"
                cells = [f"<{tag}>{tex_inline(cell, cite_map, ref_map)}</{tag}>" for cell in line.split("&")]
                tr_html.append("<tr>" + "".join(cells) + "</tr>")
            out_parts.append(f'<div class="tbl"><div class="tbl-cap">TABLE {tab_i}<br/>{tex_inline(cap, cite_map, ref_map)}</div><table>{"".join(tr_html)}</table></div>')
        elif c.startswith("\\begin{figure*}"):
            fig_i += 1
            fn = re.search(r"\\includegraphics\[[^\]]*\]\{([^}]+)\}", c).group(1).replace(".pdf", ".png")
            cap = re.search(r"\\caption\{(.*?)\}\s*\\label", c, re.S).group(1)
            uri = "file:///" + os.path.join(FIG_DIR, fn).replace("\\", "/")
            out_parts.append(f'<div class="fig-wide"><img src="{uri}" /><div class="fig-cap"><b>Fig. {fig_i}.</b> {tex_inline(cap, cite_map, ref_map)}</div></div>')
        elif c.startswith("\\begin{enumerate}") or c.startswith("\\begin{itemize}"):
            tag = "ol" if c.startswith("\\begin{enumerate}") else "ul"
            items = [it.strip() for it in c.split("\\item")[1:]]
            li_html = "".join(f"<li>{tex_inline(it.split(chr(92)+'end{')[0], cite_map, ref_map)}</li>" for it in items)
            out_parts.append(f"<{tag}>{li_html}</{tag}>")
        else:
            for para in re.split(r"\n\s*\n", c):
                p = para.strip()
                if p:
                    out_parts.append(f"<p>{tex_inline(p, cite_map, ref_map)}</p>")

    # References ordered by first citation
    ordered_refs = sorted(cite_map.items(), key=lambda kv: kv[1])
    refs_html = "".join(
        f'<div class="ref"><span class="rn">[{idx}]</span><span>{bib.get(k, html.escape(k))}</span></div>'
        for k, idx in ordered_refs
    )

    doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
@page {{ size: letter; margin: 0.58in 0.5in 0.6in 0.5in; }}
body {{ font-family: "Times New Roman", Times, Georgia, serif; font-size: 9pt; line-height: 1.18; color: #111; margin: 0; }}
.header {{ text-align: center; margin-bottom: 10pt; }}
h1 {{ font-size: 16pt; font-weight: bold; margin: 0 0 6pt 0; line-height: 1.15; }}
.authors {{ display: flex; justify-content: center; flex-wrap: wrap; gap: 14pt; font-size: 8.5pt; margin-bottom: 8pt; }}
.author b {{ font-size: 9pt; }}
.cols {{ column-count: 2; column-gap: 0.22in; text-align: justify; }}
.abstract {{ font-size: 8.4pt; margin-bottom: 6pt; }}
.kw {{ font-size: 8.2pt; margin-bottom: 8pt; }}
h2 {{ font-size: 9.5pt; font-variant: small-caps; text-align: center; margin: 10pt 0 4pt 0; border-bottom: 0.4pt solid #ccc; padding-bottom: 1pt; }}
h3 {{ font-size: 8.8pt; font-style: italic; margin: 6pt 0 2pt 0; }}
p {{ margin: 0 0 5pt 0; text-indent: 1em; }}
ul, ol {{ margin: 2pt 0 5pt 14pt; padding: 0; }}
li {{ margin-bottom: 2.5pt; }}
code {{ font-family: Consolas, monospace; font-size: 7.4pt; }}
.sc {{ font-variant: small-caps; }}
.eq {{ display: flex; justify-content: space-between; align-items: center; margin: 4pt 0; font-size: 8.5pt; padding: 0 4pt; }}
.eqn {{ font-size: 8pt; }}
.tbl {{ break-inside: avoid; margin: 6pt 0; text-align: center; }}
.tbl-cap {{ font-size: 7.5pt; margin-bottom: 2pt; font-weight: bold; }}
table {{ width: 100%; border-collapse: collapse; font-size: 7.1pt; border-top: 1pt solid #000; border-bottom: 1pt solid #000; }}
th, td {{ padding: 2pt 3pt; text-align: center; }}
th {{ border-bottom: 0.6pt solid #000; }}
td:first-child, th:first-child {{ text-align: left; }}
.fig-wide {{ column-span: all; break-inside: avoid; text-align: center; margin: 7pt 0; }}
.fig-wide img {{ width: 100%; max-width: 7.05in; height: auto; }}
.fig-cap {{ font-size: 7.6pt; text-align: justify; margin-top: 2pt; }}
.refs {{ font-size: 7.1pt; line-height: 1.15; }}
.ref {{ display: flex; gap: 4pt; margin-bottom: 2pt; text-align: left; }}
.rn {{ min-width: 18pt; }}
a {{ color: #111; text-decoration: none; }}
</style></head><body>
<div class="header">
<h1>{html.escape(title)}</h1>
<div class="authors">
<div class="author"><b>Sonali Deshmukh</b><br/>VIT Pune, India<br/>sonali.deshmukh@vit.edu</div>
<div class="author"><b>Aayush P. Kalamkar</b><br/>VIT Pune, India<br/>aayush.kalamkar24@vit.edu</div>
<div class="author"><b>Ayush R. Kale</b><br/>VIT Pune, India<br/>ayush.kale24@vit.edu</div>
<div class="author"><b>Arya A. Kale</b><br/>VIT Pune, India<br/>arya.kale24@vit.edu</div>
<div class="author"><b>Varsha V. Kanakdande</b><br/>VIT Pune, India<br/>varsha.kanakdande24@vit.edu</div>
</div></div>
<div class="cols">
<div class="abstract"><b><i>Abstract</i>—</b>{abstract_html}</div>
<div class="kw"><b><i>Index Terms</i>—</b>{kw_html}</div>
{"".join(out_parts)}
<h2>References</h2>
<div class="refs">{refs_html}</div>
</div></body></html>"""
    with open(HTML_PATH, "w", encoding="utf-8") as f:
        f.write(doc)

    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    chrome = next((p for p in chrome_candidates if os.path.exists(p)), None)
    if not chrome:
        print("No headless Chromium/Edge found!", file=sys.stderr)
        sys.exit(1)
    url = "file:///" + HTML_PATH.replace("\\", "/")
    subprocess.run(
        [chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--print-to-pdf={PDF_PATH}", url],
        check=True,
    )
    os.makedirs(os.path.dirname(COPY_PDF_PATH), exist_ok=True)
    shutil.copy2(PDF_PATH, COPY_PDF_PATH)
    # Count PDF pages directly
    pdf_bytes = open(PDF_PATH, "rb").read()
    pages = len(re.findall(rb"/Type\s*/Page\b", pdf_bytes))
    print(f"[build-pdf-v2] Built {PDF_PATH} ({len(pdf_bytes)/1024:.1f} KB, ~{pages} pages); copied to {COPY_PDF_PATH}")


if __name__ == "__main__":
    main()
