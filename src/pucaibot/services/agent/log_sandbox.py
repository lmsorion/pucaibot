"""Kubernetes Python execution. Author: 连茂森（AI）."""
import base64, json, os, time, ssl, urllib.request, hashlib, re
from pathlib import Path

def root():
    return Path(os.environ.get('LOG_ANALYSIS_ROOT','/analysis'))

def environment_key(packages):
    if not isinstance(packages,list) or not 1 <= len(packages) <= 12 or any(not isinstance(p,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9][A-Za-z0-9_.+!-]*',p) for p in packages):
        raise ValueError('Use 1-12 package==version requirements, no URLs or options')
    return hashlib.sha256(json.dumps([os.environ.get('LOG_ANALYSIS_IMAGE','pucaibot/log-python:0.1.0'), sorted(set(packages))]).encode()).hexdigest()[:24]

def api(path,body=None,raw=False):
    token=Path('/var/run/secrets/kubernetes.io/serviceaccount/token').read_text().strip()
    ctx=ssl.create_default_context(cafile='/var/run/secrets/kubernetes.io/serviceaccount/ca.crt')
    url='https://'+os.environ['KUBERNETES_SERVICE_HOST']+':'+os.environ.get('KUBERNETES_SERVICE_PORT','443')+path
    req=urllib.request.Request(url,data=None if body is None else json.dumps(body).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,context=ctx,timeout=20) as r:
        data=r.read(2*1024*1024)
    return data.decode() if raw else json.loads(data)

EXECUTE=r'''
import subprocess,sys,os,json,resource,signal,pathlib,base64,shutil,ctypes,platform,errno
resource.setrlimit(resource.RLIMIT_FSIZE,(1048576,1048576))
resource.setrlimit(resource.RLIMIT_NPROC,(128,128))
for item in pathlib.Path('/previous').glob('*'):
 if item.is_file() and not item.is_symlink() and item.stat().st_size<262144 and item.name not in ('stdout','stderr','result.json'):
  shutil.copyfile(item,pathlib.Path('/output')/item.name)
env={'PATH':os.environ.get('PATH',''),'HOME':'/tmp','PYTHONPATH':'/code:/env/site','PYTHONDONTWRITEBYTECODE':'1','MPLCONFIGDIR':'/tmp/mpl','OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
def isolate_network():
 # Author: 连茂森（AI）. Enforced in the child, inherited across exec and descendants.
 machine=platform.machine()
 architectures={'x86_64':(0xc000003e,[41,42,425,426,427]),'aarch64':(0xc00000b7,[198,203,425,426,427])}
 if machine not in architectures:raise RuntimeError('Unsupported seccomp architecture')
 arch,denied=architectures[machine]
 class Filter(ctypes.Structure):_fields_=[('code',ctypes.c_ushort),('jt',ctypes.c_ubyte),('jf',ctypes.c_ubyte),('k',ctypes.c_uint)]
 class Program(ctypes.Structure):_fields_=[('len',ctypes.c_ushort),('filter',ctypes.POINTER(Filter))]
 instructions=[(0x20,0,0,4),(0x15,1,0,arch),(0x06,0,0,0x80000000),(0x20,0,0,0),(0x35,0,1,0x40000000),(0x06,0,0,0x00050000|errno.EPERM)]
 for number in denied:instructions.extend([(0x15,0,1,number),(0x06,0,0,0x00050000|errno.EPERM)])
 instructions.append((0x06,0,0,0x7fff0000))
 filters=(Filter*len(instructions))(*(Filter(*x) for x in instructions));program=Program(len(instructions),filters)
 libc=ctypes.CDLL(None,use_errno=True)
 if libc.prctl(38,1,0,0,0)!=0 or libc.prctl(22,2,ctypes.byref(program),0,0)!=0:raise RuntimeError('Cannot enforce network seccomp')
with open('/output/stdout','w') as out,open('/output/stderr','w') as err:
 p=subprocess.Popen([sys.executable,sys.argv[1]],stdout=out,stderr=err,env=env,start_new_session=True,preexec_fn=isolate_network)
 try:code=p.wait(timeout=60); timed=False
 except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait();code=-1;timed=True
r={'exit_code':code,'timed_out':timed}
for k in ['stdout','stderr']:
 with open('/output/'+k) as f:r[k]=f.read(24000)
r['output_truncated']=any(os.path.getsize('/output/'+k)>24000 for k in ['stdout','stderr'])
r['artifacts']={}
budget=262144
for item in pathlib.Path('/output').glob('*'):
 if item.name in ('stdout','stderr','result.json') or item.is_symlink() or not item.is_file():continue
 size=item.stat().st_size
 if size>budget:continue
 r['artifacts'][item.name]=base64.b64encode(item.read_bytes()).decode();budget-=size
print('ANALYSIS_RESULT='+json.dumps(r),flush=True)
'''
INSTALL=r'''
import sys,subprocess,json,pathlib
p=subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','--no-cache-dir','--only-binary=:all:','--target','/env/site',*json.loads(sys.argv[1])],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=150)
if p.returncode:raise RuntimeError(p.stdout[-5000:].decode(errors='replace'))
import importlib.metadata
packages={}
for paths in (None,['/env/site']):
 for d in importlib.metadata.distributions(**({} if paths is None else {'path':paths})):
  packages[d.metadata['Name'].lower().replace('_','-')]={'name':d.metadata['Name'],'version':d.version}
pathlib.Path('/env/resolved.json').write_text(json.dumps(sorted(packages.values(),key=lambda x:x['name'])))
pathlib.Path('/env/ready').write_text('ready')
'''

def job(task_id,step,environment='',packages=None):
    ns=os.environ.get('POD_NAMESPACE','pucaibot');name='log-'+task_id[:20]+'-'+step
    install=packages is not None; deadline=180 if install else 75
    if install:
        mounts=[{'name':'data','mountPath':'/env','subPath':'environments/'+environment}]
        command=['python','-c',INSTALL,json.dumps(packages)]
    else:
        # 作者：连茂森（AI）。可信统计工具随只读代码目录提供，不修改Python标准库。
        from pucaibot.services.agent import analysis_tools, cpu_analysis
        code_dir=root()/'tasks'/task_id/'code'
        code_dir.mkdir(parents=True,exist_ok=True)
        (code_dir/'analysis_tools.py').write_text(Path(analysis_tools.__file__).read_text(encoding='utf-8-sig'),encoding='utf-8')
        (code_dir/'cpu_analysis.py').write_text(Path(cpu_analysis.__file__).read_text(encoding='utf-8-sig'),encoding='utf-8')
        mounts=[{'name':'data','mountPath':'/input','subPath':'tasks/'+task_id+'/input','readOnly':True},{'name':'output','mountPath':'/output'} ,{'name':'data','mountPath':'/previous','subPath':'tasks/'+task_id+'/work','readOnly':True},{'name':'data','mountPath':'/code','subPath':'tasks/'+task_id+'/code','readOnly':True}]
        if environment:mounts.append({'name':'data','mountPath':'/env','subPath':'environments/'+environment,'readOnly':True})
        command=['python','-c',EXECUTE,'/code/'+step+'.py']
    container={'name':'python','image':os.environ.get('LOG_ANALYSIS_IMAGE','pucaibot/log-python:0.1.0'),'command':command,'workingDir':'/tmp' if install else '/output','volumeMounts':mounts+[{'name':'tmp','mountPath':'/tmp'}],'securityContext':{'runAsNonRoot':True,'runAsUser':10001,'allowPrivilegeEscalation':False,'readOnlyRootFilesystem':True,'capabilities':{'drop':['ALL']},'seccompProfile':{'type':'RuntimeDefault'}},'resources':{'requests':{'cpu':'100m','memory':'128Mi'},'limits':{'cpu':'2','memory':'2Gi','ephemeral-storage':'1Gi'}}}
    if install:container['env']=[{'name':'PIP_INDEX_URL','value':os.environ.get('LOG_ANALYSIS_PACKAGE_INDEX','https://pypi.org/simple')}]
    body={'apiVersion':'batch/v1','kind':'Job','metadata':{'name':name,'labels':{'purpose':'log-analysis'}},'spec':{'backoffLimit':0,'activeDeadlineSeconds':deadline,'ttlSecondsAfterFinished':600,'template':{'metadata':{'labels':{'purpose':'log-analysis','network':'installer' if install else 'isolated'}},'spec':{'restartPolicy':'Never','automountServiceAccountToken':False,'securityContext':{'fsGroup':10001},'containers':[container],'volumes':[{'name':'data','persistentVolumeClaim':{'claimName':'log-analysis-data'}},{'name':'tmp','emptyDir':{'medium':'Memory','sizeLimit':'128Mi'}},{'name':'output','emptyDir':{'medium':'Memory','sizeLimit':'128Mi'}}]}}}}
    prefix='/apis/batch/v1/namespaces/'+ns+'/jobs';api(prefix,body)
    for _ in range(deadline+30):
        status=api(prefix+'/'+name).get('status',{})
        if status.get('failed'):raise RuntimeError('Python Job failed or timed out: '+name)
        if status.get('succeeded'):
            if install:return
            pods=api('/api/v1/namespaces/'+ns+'/pods?labelSelector=job-name%3D'+name)
            pod=pods['items'][0]['metadata']['name']
            log=api('/api/v1/namespaces/'+ns+'/pods/'+pod+'/log?container=python&limitBytes=1000000',raw=True)
            marker='ANALYSIS_RESULT='
            if marker not in log:raise RuntimeError('Python result missing')
            result=json.loads(log.rsplit(marker,1)[1].strip())
            output=root()/'tasks'/task_id/'work'
            for filename,encoded in result.pop('artifacts',{}).items():
                if re.fullmatch(r'[A-Za-z0-9_.-]{1,120}',filename) and filename not in ('.','..','result.json'):
                    (output/filename).write_bytes(base64.b64decode(encoded,validate=True))
            (output/'result.json').write_text(json.dumps(result),encoding='utf-8')
            return
        time.sleep(1)
    raise TimeoutError('Job wait timeout: '+name)
