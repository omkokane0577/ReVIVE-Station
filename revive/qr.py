"""QR code generation (ISO/IEC 18004). The code encodes only the record URL; full results stay in SQLite."""
import io

import qrcode
import qrcode.image.svg


def record_url(base_url, record_id):
    return f"{base_url.rstrip('/')}/r/{record_id}"


def svg(data, box_size=10):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=box_size, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    s = buf.getvalue().decode()
    # drop the XML prolog so it can be inlined in HTML
    return s[s.index("<svg"):]


def png(data, box_size=10):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=box_size, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return buf.getvalue()
