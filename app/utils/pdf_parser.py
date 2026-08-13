import pymupdf

def extract_text_from_pdf(file_bytes: bytes) -> str:
    """
    Extracts raw text content from a PDF file using PyMuPDF.
    """
    if not file_bytes:
        return ""
    
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    text_chunks = []
    
    for page in doc:
        page_text = page.get_text()
        if page_text:
            text_chunks.append(page_text)
            
    doc.close()
    return "\n\n".join(text_chunks).strip()
