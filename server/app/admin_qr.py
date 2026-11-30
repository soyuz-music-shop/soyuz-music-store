"""Local QR matrix, vendored qrcode 8.2 BSD license; no secret-bearing HTTP requests."""
import base64
from urllib.parse import quote,urlencode
from app.vendor_qrcode import QRCode, ERROR_CORRECT_M

def enrollment_qr(seed,email):
    if len(seed)!=20:raise ValueError('seed length')
    secret=base64.b32encode(seed).decode('ascii')
    issuer='SOYUZ MUSIC Store'
    uri='otpauth://totp/'+quote(issuer+':'+email,safe='')+'?'+urlencode({'secret':secret,'issuer':issuer,'algorithm':'SHA1','digits':6,'period':30})
    qr=QRCode(error_correction=ERROR_CORRECT_M,border=4,box_size=1);qr.add_data(uri);qr.make(fit=True)
    return {'secret':secret,'matrix':[[int(v) for v in row] for row in qr.get_matrix()]}
