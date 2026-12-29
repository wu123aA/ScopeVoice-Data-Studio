"""Issue a single IP-bound leaf. Issuer private key exists in memory only."""
import argparse,datetime as dt,ipaddress,json,hashlib,os,socket,subprocess,sys
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization as enc
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
ROOT=Path(__file__).resolve().parents[1]

def issue(folder,ip,days=90):
    address=ipaddress.IPv4Address(ip)
    folder.mkdir(exist_ok=False,parents=True)
    if os.name=='nt':
        who=subprocess.check_output(['whoami','/user','/fo','csv','/nh']).strip().split(b',')[-1].strip(b'"').decode('ascii')
        subprocess.run(['icacls',str(folder),'/inheritance:r','/grant:r',f'*{who}:(OI)(CI)F','*S-1-5-18:(OI)(CI)F'],check=True,stdout=subprocess.DEVNULL)
    now=dt.datetime.now(dt.timezone.utc)
    def name(text):return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,text)])
    issuer=name('ScopeVoice Lab '+ip+' '+now.strftime('%Y%m%d-%H%M%S'))
    ca=rsa.generate_private_key(public_exponent=65537,key_size=3072)
    leaf=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    def cert(key,is_ca):
        b=(x509.CertificateBuilder().issuer_name(issuer).subject_name(issuer if is_ca else name(ip))
            .serial_number(x509.random_serial_number()).public_key(key.public_key())
            .not_valid_before(now-dt.timedelta(minutes=10)).not_valid_after(now+dt.timedelta(days=days+int(is_ca)))
            .add_extension(x509.BasicConstraints(ca=is_ca,path_length=0 if is_ca else None),True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()),False)
            .add_extension(x509.KeyUsage(True,False,not is_ca,False,False,is_ca,is_ca,None,None),True))
        if not is_ca:
            b=b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]),False).add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),False)
        return b.sign(ca,hashes.SHA256())
    public=cert(ca,True)
    server=cert(leaf,False)
    (folder/'server.key').write_bytes(leaf.private_bytes(enc.Encoding.PEM,enc.PrivateFormat.PKCS8,enc.NoEncryption()))
    (folder/'server.pem').write_bytes(server.public_bytes(enc.Encoding.PEM))
    (folder/'root.pem').write_bytes(public.public_bytes(enc.Encoding.PEM))
    (folder/'ScopeVoice-Lab.cer').write_bytes(public.public_bytes(enc.Encoding.DER))
    return public.fingerprint(hashes.SHA256()).hex().upper()

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('address',type=ipaddress.IPv4Interface,help='WLAN IPv4/prefix')
    p.add_argument('--port',type=int,default=8443)
    p.add_argument('--rotate',action='store_true')
    a=p.parse_args()
    if not any(a.address.network.subnet_of(ipaddress.ip_network(net)) for net in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')) or not 1<=a.port<=65535 or a.port==8768:
        sys.exit('必须指定有效私网地址、实际前缀和独立端口')
    ip=str(a.address.ip)
    with socket.socket() as s:s.bind((ip,0))
    out=ROOT/'scripts/lan.json'
    if out.exists() and not a.rotate:sys.exit('已有配置。先同步旧浏览器草稿、停止 LAN、核对地址并备份配置，再显式 --rotate')
    folder=ROOT/'certs'/('lab-'+dt.datetime.now().strftime('%Y%m%d-%H%M%S'))
    fingerprint=issue(folder,ip)
    config=dict(bind=ip,hostname=ip,port=a.port,network=str(a.address.network),
                certificate=str((folder/'server.pem').relative_to(ROOT)),private_key=str((folder/'server.key').relative_to(ROOT)),
                ca=str((folder/'root.pem').relative_to(ROOT)))
    if out.exists():(folder/'previous.json').write_bytes(out.read_bytes())
    temp=folder/'new.json'
    temp.write_text(json.dumps(config,indent=2))
    temp.replace(out)
    print(folder/'ScopeVoice-Lab.cer',fingerprint,sep='\n')
