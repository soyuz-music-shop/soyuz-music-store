"""Host cron entry point installed separately from the verified release."""
import fcntl,json,os,pathlib,re,subprocess as sp,sys

ROOT=pathlib.Path('/home/dockeruser/docker/soyuz-store')
WEB='soyuz-store-web-1'
JOB='soyuz-store-vk-refresh'
MEDIA=ROOT/'media'/'editorial'

def docker(*args,data=b'',timeout=20):
    return sp.run(['docker',*args],input=data,stdout=sp.PIPE,stderr=sp.DEVNULL,
                  timeout=timeout,check=True).stdout

def sync():
    control=ROOT/'runtime/deploy-control'
    if (control/'pending-code-v2.json').exists():raise RuntimeError('deploy')
    image=json.loads((control/'approved-live.json').read_bytes())['image']
    if not re.fullmatch('sha256:[0-9a-f]{64}',image):raise RuntimeError('image')
    if docker('inspect','-f','{{.Image}}',WEB).decode().strip()!=image:raise RuntimeError('drift')
    if MEDIA.resolve()!=MEDIA or not (MEDIA/'feed.json').is_file():raise RuntimeError('media')
    web=['exec','-i',WEB,'python','-B','-m','app.vk_job']
    channel=os.urandom(32)
    packet=docker(*web,'export',data=channel)
    args=['run','--rm','-i','--name',JOB,'--pull=never','--network','soyuz-store-vk-egress',
          '--user',f'{os.getuid()}:{os.getgid()}','--read-only','--cap-drop','ALL',
          '--security-opt','no-new-privileges','--memory','384m','--pids-limit','48',
          '--cpus','0.5','--no-healthcheck','--log-driver','none',
          '--mount',f'type=bind,source={MEDIA},target=/app/media/editorial',
          '--entrypoint','python',image,'-B','-m','app.vk_job','sync']
    report=docker(*args,data=channel+packet,timeout=255)
    if docker('inspect','-f','{{.Image}}',WEB).decode().strip()!=image:raise RuntimeError('deployment changed')
    if docker(*web,'record',data=report).strip()!=b'VK_SYNC_OK':raise RuntimeError('sync')

if __name__=='__main__':
    os.umask(0o077)
    try:
        with (ROOT/'runtime/vk-sync.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            sync()
        print('VK_SYNC_PASS')
    except Exception:
        sys.exit('VK_SYNC_HOLD')
