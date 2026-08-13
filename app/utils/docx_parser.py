import io
import docx

def extract_text_from_docx(file_bytes: bytes) -> str:
    """
    Extracts raw text content from a DOCX file using python-docx.
    """
    if not file_bytes:
        return ""
    
    file_stream = io.BytesIO(file_bytes)
    doc = docx.Document(file_stream)
    text_chunks = [p.text for p in doc.paragraphs if p.text.strip()]
    
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_text:
                text_chunks.append(row_text)
                
    return "\n".join(text_chunks).strip()
