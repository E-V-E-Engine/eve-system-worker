"""Generate PDF and DOCX files from markdown/text"""
from io import BytesIO
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Preformatted
from reportlab.lib.enums import TA_LEFT, TA_CENTER
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
try:
    from docx import Document
    from docx.shared import Pt, Inches
    from docx.enum.text import WD_ALIGN_PARAGRAPH
except ImportError:
    Document = None

try:
    import markdown
except ImportError:
    markdown = None


def markdown_to_text(md_text: str) -> str:
    """Convert markdown to plain text"""
    if markdown:
        import re
        # Simple markdown to text conversion
        text = md_text
        # Headers
        text = re.sub(r'^###\s+(.+)$', r'\1', text, flags=re.MULTILINE)
        text = re.sub(r'^##\s+(.+)$', r'\n=== \1 ===\n', text, flags=re.MULTILINE)
        text = re.sub(r'^#\s+(.+)$', r'\n=== \1 ===\n', text, flags=re.MULTILINE)
        # Bold/italic
        text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
        text = re.sub(r'\*(.+?)\*', r'\1', text)
        # Code blocks
        text = re.sub(r'```(\w*)\n(.+?)```', r'\n--- CODE ---\n\2\n--- END CODE ---\n', text, flags=re.DOTALL)
        # Inline code
        text = re.sub(r'`(.+?)`', r'\1', text)
        return text
    return md_text


def preprocess_markdown(content: str) -> str:
    """
    Fix common AI formatting issues before markdown conversion:
    - Inline numbered lists: "text 1. Item one 2. Item two" → proper newline-separated list
    - Inline bullet runs: "- item1 - item2" jammed on one line → each on its own line
    """
    import re

    # ── Step 1: split inline numbered lists ──────────────────────────────────
    def fix_inline_numbered(text: str) -> str:
        lines = text.split('\n')
        result = []
        for line in lines:
            stripped = line.strip()
            # Skip table rows
            if '|' in stripped:
                result.append(line)
                continue
            # Skip lines that are already a proper list item or heading
            if re.match(r'^(\s*[-*+]|\s*\d+\.|\s*#)', stripped):
                result.append(line)
                continue
            # Check if line contains inline numbered list items
            if re.search(r'\s\d+\.\s', stripped):
                intro_match = re.match(r'^(.*?[:\.])\s*(\d+\.\s)', stripped)
                if intro_match:
                    intro = intro_match.group(1).strip()
                    rest = stripped[len(intro_match.group(1)):].strip()
                    items = re.split(r'\s+(?=\d+\.\s)', rest)
                    result.append(intro)
                    result.append('')
                    for item in items:
                        item = item.strip()
                        if item:
                            result.append(item)
                    result.append('')
                else:
                    items = re.split(r'\s+(?=\d+\.\s)', stripped)
                    for item in items:
                        item = item.strip()
                        if item:
                            result.append(item)
                    result.append('')
            else:
                result.append(line)
        return '\n'.join(result)

    # ── Step 2: split inline bullet runs ─────────────────────────────────────
    def fix_inline_bullets(text: str) -> str:
        lines = text.split('\n')
        result = []
        for line in lines:
            stripped = line.strip()
            # Skip table rows
            if '|' in stripped:
                result.append(line)
                continue
            # Already a standalone bullet on its own line
            if re.match(r'^[-*+]\s', stripped):
                result.append(line)
                continue

            # ── Inline hyphen bullets: "text - item A - item B" ──
            if len(re.findall(r'(?<!\w)-\s', stripped)) >= 2:
                items = re.split(r'\s+-\s+', stripped)
                for item in items:
                    item = item.strip().lstrip('-').strip()
                    if item:
                        result.append(f'- {item}')
                result.append('')
                continue

            # ── Inline asterisk bullets ──
            inline_star_bullets = re.findall(r'(?<!\*)\*(?!\*)', stripped)
            if len(inline_star_bullets) >= 2:
                parts = re.split(r'\s+(?<!\*)\*(?!\*)\s+', stripped)
                first = parts[0].strip()
                rest = parts[1:]
                if first and rest:
                    result.append(first)
                    result.append('')
                    for item in rest:
                        item = item.strip()
                        if item:
                            result.append(f'- {item}')
                    result.append('')
                else:
                    for item in parts:
                        item = item.strip()
                        if item:
                            result.append(f'- {item}')
                    result.append('')
                continue

            result.append(line)
        return '\n'.join(result)

    content = fix_inline_numbered(content)
    content = fix_inline_bullets(content)
    return content


def generate_pdf(content: str, title: str = "Document") -> tuple[BytesIO, str]:
    """Generate PDF from Markdown content using xhtml2pdf, returns (file_data, filename)"""
    from xhtml2pdf import pisa
    import markdown
    import re

    # ── DYNAMIC TITLE: extract first h2 heading and use it as the page title ──
    match = re.search(r'^##\s+(.+)$', content, flags=re.MULTILINE)
    if match:
        title = match.group(1).strip()
        # Remove it from content so it doesn't render again as a subheading
        content = content[:match.start()] + content[match.end():]

    buffer = BytesIO()

    # Pre-process to fix inline list formatting issues from LLM output
    content = preprocess_markdown(content)

    # Safety check: fix unclosed code blocks
    if len(re.findall(r'^```', content, flags=re.MULTILINE)) % 2 != 0:
        content += '\n```\n'

    # Convert markdown to HTML
    html_body = markdown.markdown(content, extensions=['tables', 'fenced_code'])

    # Transform <pre> blocks into div-based code blocks for better rendering
    import html

    def transform_code_block(match):
        inner_html = match.group(1)
        if inner_html.endswith('\n'):
            inner_html = inner_html[:-1]
        inner_html = inner_html.replace('\n', '<br/>\n')
        while '  ' in inner_html:
            inner_html = inner_html.replace('  ', '&nbsp; ')
        return f'<div class="code-box">{inner_html}</div>'

    html_body = re.sub(r'<pre><code[^>]*>(.*?)</code></pre>', transform_code_block, html_body, flags=re.DOTALL)
    html_body = re.sub(r'<pre>(.*?)</pre>', transform_code_block, html_body, flags=re.DOTALL)

    # Build complete HTML document
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        @page {{
            size: letter portrait;
            margin: 2.2cm 2.4cm 2.5cm 2.4cm;
            @frame footer_frame {{
                -pdf-frame-content: footer_content;
                left: 50pt; width: 512pt; top: 772pt; height: 20pt;
            }}
        }}
        body {{
            font-family: Helvetica, Arial, sans-serif;
            color: #1a1a2e;
            font-size: 11.5pt;
            line-height: 1.75;
            text-align: justify;
        }}
        h1 {{
            color: #0f0c29;
            text-align: center;
            font-size: 26pt;
            font-weight: bold;
            letter-spacing: 0.5pt;
            padding-bottom: 14px;
            margin-bottom: 6px;
            border-bottom: 3px solid #302b63;
        }}
        .subtitle-line {{
            text-align: center;
            color: #757575;
            font-size: 10pt;
            margin-bottom: 32px;
        }}
        h2 {{
            color: #302b63;
            font-size: 15pt;
            font-weight: bold;
            margin-top: 30px;
            margin-bottom: 10px;
            padding-left: 10px;
            border-left: 4px solid #302b63;
        }}
        h3 {{
            color: #1a6fa8;
            font-size: 12.5pt;
            font-weight: bold;
            margin-top: 18px;
            margin-bottom: 6px;
        }}
        h4 {{
            color: #24243e;
            font-size: 11.5pt;
            font-weight: bold;
            margin-top: 12px;
        }}
        p {{
            margin-bottom: 10px;
            text-align: justify;
        }}
        ul, ol {{
            margin-bottom: 12px;
            margin-left: 22px;
            text-align: left;
        }}
        li {{
            margin-bottom: 5px;
            line-height: 1.6;
        }}
        strong {{
            color: #302b63;
            font-weight: bold;
        }}
        em {{
            color: #444;
            font-style: italic;
        }}
        code {{
            font-family: Courier, monospace;
            font-size: 10pt;
            background-color: #f5f5f5;
            color: #24292e;
            padding: 2px 4px;
            border-radius: 3px;
        }}
        .code-box {{
            background-color: #f7f7f9;
            color: #24292e;
            border-left: 4px solid #d1d5da;
            padding: 12px 16px;
            font-family: Courier, monospace;
            font-size: 9.5pt;
            margin: 16px 0;
            line-height: 1.4;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin: 20px 0;
            font-size: 10.5pt;
        }}
        th {{
            background-color: #302b63;
            color: #ffffff;
            padding: 9px 12px;
            text-align: left;
            font-weight: bold;
        }}
        td {{
            border: 1px solid #d0d0e8;
            padding: 8px 12px;
            text-align: left;
        }}
        tr:nth-child(even) td {{
            background-color: #f5f5ff;
        }}
        img {{
            max-width: 100%;
            display: block;
            margin: 20px auto;
            border: 1px solid #d0d0e8;
        }}
        .title-block {{
            margin-bottom: 24px;
            text-align: center;
        }}
        .divider {{
            border: none;
            border-top: 1px solid #d0d0e8;
            margin: 20px 0;
        }}
    </style>
    </head>
    <body>
        <div id="footer_content" style="text-align:center; font-size:9pt; color:#888888; border-top: 1px solid #d0d0e8; padding-top:4px;">
            E.V.E. System &mdash; Generated Document | Page <pdf:pagenumber>
        </div>

        <div class="title-block">
            <h1>{title.replace('_', ' ')}</h1>
            <div class="subtitle-line">Generated by E.V.E. &mdash; Execution Versatility Engine</div>
        </div>
        <hr class="divider">

        {html_body}
    </body>
    </html>
    """

    # Custom fetcher to bypass Pollinations 403 blocking default python user-agents
    def custom_fetcher(url, basepath=None):
        import requests
        if url.startswith('http'):
            try:
                headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
                response = requests.get(url, headers=headers, timeout=10)
                if response.status_code == 200:
                    return dict(string=response.content, mime_type=response.headers.get('content-type', ''))
            except Exception as e:
                print(f"⚠️ Failed to fetch image {url}: {e}")
        return None

    pisa_status = pisa.CreatePDF(html_content, dest=buffer, link_callback=custom_fetcher)

    if pisa_status.err:
        print("❌ Error generating PDF with xhtml2pdf")

    buffer.seek(0)
    safe_title = re.sub(r'[<>:"/\\|?*]', '', title).strip()
    filename = f"{safe_title[:80]}.pdf"
    return buffer, filename


def generate_docx(content: str, title: str = "Document") -> tuple[BytesIO, str]:
    """Generate DOCX from content, returns (file_data, filename)"""
    if not Document:
        raise ImportError("python-docx not installed. Run: pip install python-docx")

    import re

    # ── DYNAMIC TITLE: extract first h2 heading and use it as the document title ──
    match = re.search(r'^##\s+(.+)$', content, flags=re.MULTILINE)
    if match:
        title = match.group(1).strip()
        content = content[:match.start()] + content[match.end():]

    buffer = BytesIO()
    doc = Document()

    # Title
    title_para = doc.add_paragraph(title.replace('#', '').strip())
    title_para.runs[0].bold = True
    title_para.runs[0].font.size = Pt(18)
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # Content
    lines = content.split('\n')
    for line in lines:
        line = line.strip()
        if not line:
            doc.add_paragraph()
            continue

        if line.startswith('###'):
            p = doc.add_paragraph(line.lstrip('#').strip().replace('**', ''))
            p.runs[0].font.size = Pt(14)
            p.runs[0].bold = True
        elif line.startswith('##'):
            p = doc.add_paragraph(line.lstrip('#').strip().replace('**', ''))
            p.runs[0].font.size = Pt(16)
            p.runs[0].bold = True
        elif line.startswith('#'):
            p = doc.add_paragraph(line.lstrip('#').strip().replace('**', ''))
            p.runs[0].font.size = Pt(18)
            p.runs[0].bold = True
        elif line.startswith('-') or line.startswith('*'):
            p = doc.add_paragraph(line.lstrip('-*').strip().replace('**', ''))
            p.style = 'List Bullet'
        elif line.startswith(('1.', '2.', '3.', '4.', '5.', '6.', '7.', '8.', '9.')):
            p = doc.add_paragraph(line[3:].strip().replace('**', ''))
            p.style = 'List Number'
        else:
            p = doc.add_paragraph(line.replace('**', '').replace('`', ''))

    doc.save(buffer)
    buffer.seek(0)

    safe_title = re.sub(r'[<>:"/\\|?*]', '', title).strip()
    filename = f"{safe_title[:80]}.docx"
    return buffer, filename


def generate_file(content: str, file_type: str = "pdf", title: str = "Document") -> tuple[BytesIO, str, str]:
    """
    Generate file from content.
    The first ## heading in the content will automatically become the document title.
    Returns: (file_data, filename, mime_type)
    """
    file_type = file_type.lower()

    if file_type == "pdf":
        data, filename = generate_pdf(content, title)
        return data, filename, "application/pdf"
    elif file_type in ["docx", "doc"]:
        data, filename = generate_docx(content, title)
        return data, filename, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        raise ValueError(f"Unsupported file type: {file_type}")