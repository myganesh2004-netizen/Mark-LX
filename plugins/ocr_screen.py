from plugins._lviii_helper import payload,json_result
PLUGIN=payload("ocr_screen","OCR the full screen or a region.",{"region":{"type":"ARRAY","items":{"type":"INTEGER"}}})
def run(parameters,player=None,session_memory=None):
    try:
        import mss
        from PIL import Image
        with mss.mss() as s:img=s.grab(s.monitors[1])
        from PIL import Image
        pil=Image.frombytes("RGB",img.size,img.rgb)
        try:
            import pytesseract
            text=pytesseract.image_to_string(pil)
            return json_result("done","ocr_screen",text=text[:4000])
        except Exception:
            return json_result("failed","ocr_screen",reason="local OCR engine is not installed")
    except Exception as exc:return json_result("failed","ocr_screen",reason=str(exc))
