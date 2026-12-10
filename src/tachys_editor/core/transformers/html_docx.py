import docx.text.paragraph
from docx import Document
from docx.shared import Pt, Cm, Length
from tachys_editor.shared.settings import __version__
from tachys_editor.shared.warnings import warn_os_error, warn_permission_error
from bs4 import BeautifulSoup
from bs4.element import Tag, NavigableString
from pathlib import Path
from PySide6.QtWidgets import QMessageBox


class HTML2Docx:
    def __init__(self, parent=None):
        self.doc = Document()
        self.parent = parent

    @staticmethod
    def format_paragraph(node: Tag, paragraph: docx.text.paragraph.Paragraph, font_size: int | None = None):
        for content in node.contents:
            if isinstance(content, NavigableString):
                text = str(content).replace("\n", "")
                if not text:
                    continue
                run = paragraph.add_run(text)
                if font_size is not None:
                    run.font.size = Pt(font_size)
            elif isinstance(content, Tag):
                text = content.get_text().replace("\n", "")
                if not text:
                    continue
                run = paragraph.add_run(text)
                if font_size is not None:
                    run.font.size = Pt(font_size)
                if content.name in ["i", "em"]:
                    run.font.italic = True
                elif content.name in ["b", "strong"]:
                    run.font.bold = True
                elif content.name == "sup":
                    run.font.superscript = True
                elif content.name == 'u':
                    run.font.unicode = True


    def convert(self, html: Path | str, output_path: str):
        self.doc = Document()
        section = self.doc.sections[0]
        usable_width = Length(section.page_width - section.left_margin - section.right_margin)
        if isinstance(html, Path):
            soup = BeautifulSoup(open(html, encoding='utf-8'), 'html.parser')
        else:
            soup = BeautifulSoup(html, 'html.parser')
        style = self.doc.styles['Normal']
        font = style.font
        font.name = 'IFAO-Grec Unicode'
        font.size = Pt(11)
        intro_paragraph = self.doc.add_paragraph()
        intro_run = intro_paragraph.add_run(f'This document has been created with TACHYS Editor v{__version__}.\n')
        intro_run.font.italic = True
        refs = soup.find('p', attrs={'class': 'references'})
        paragraph = self.doc.add_paragraph()
        self.format_paragraph(refs, paragraph)
        text_parts = soup.find_all('div', attrs={'class': 'textpart'})
        if not text_parts:
            text_parts = soup.find_all('table')
        for text_part in text_parts:
            text_part_name = text_part.find_next('h3', attrs={'class': 'textpart'})
            if text_part_name:
                self.doc.add_heading(text_part_name.get_text(strip=True), 1)
            if not text_part.name == 'table':
                table = text_part.find_next('table')
            else:
                table = text_part
            trs = table.find_all('tr')
            num_rows = len(trs)
            num_cells = (max([len(row.find_all('td')) for row in trs]))
            docx_table = self.doc.add_table(num_rows, num_cells)
            docx_table.autofit = False
            for i in range(len(trs)):
                cells = docx_table.rows[i].cells
                tds = trs[i].find_all('td')
                for j in range(len(tds)):
                    paragraph = cells[j].paragraphs[0]
                    self.format_paragraph(tds[j], paragraph)
                    td_classes = tds[j].get('class')
                    if td_classes:
                        if 'lb' in td_classes:
                            cells[j].width = Cm(1.5)
                    else:
                        cells[j].width = Cm(usable_width.cm - 1.5)
                    for paragraph in cells[j].paragraphs:
                        paragraph.paragraph_format.space_before = Pt(0)
                        paragraph.paragraph_format.space_after = Pt(0)
            apparatus = text_part.find_next('p', attrs={'class': 'apparatus'})
            if apparatus:
                app_paragraph = self.doc.add_paragraph()
                app_paragraph.paragraph_format.space_before = Pt(24)
                self.format_paragraph(apparatus, app_paragraph, 9)

        try:
            self.doc.save(output_path)
            QMessageBox.information(self.parent, 'Success', f'Successfully wrote {output_path}.')
        except PermissionError:
            warn_permission_error(self.parent)
        except OSError as e:
            warn_os_error(e, self.parent)
