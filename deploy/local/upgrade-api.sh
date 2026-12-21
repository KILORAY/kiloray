#!/bin/bash
# Run in the user's normal terminal: refresh only this project's API processes.
set -euo pipefail
project_root="$(cd -- "$(dirname -- "$0")/../.." && pwd)"
export PYTHONPYCACHEPREFIX=/tmp/kiloray-pycache
native_image=false
backup_test=false
workflow_test=false
interfaces_only=false
creation_test=false
for argument in "$@"; do
  case "$argument" in
    --native-image) native_image=true ;;
    --backup-test) backup_test=true ;;
    --workflow-test) workflow_test=true ;;
    --interfaces-only) interfaces_only=true ;;
    --creation-test) creation_test=true ;;
    *) printf '%s\n' 'Usage: upgrade-api.sh [--native-image] [--backup-test] [--workflow-test] [--interfaces-only] [--creation-test]'; exit 2 ;;
  esac
done
if [[ "$interfaces_only" == true && ( "$native_image" == true || "$backup_test" == true || "$workflow_test" == true || "$creation_test" == true ) ]]; then
  printf '%s\n' '--interfaces-only cannot be combined with cloud/image acceptance options'
  exit 2
fi
if [[ "$creation_test" == true && ( "$native_image" == true || "$backup_test" == true || "$workflow_test" == true ) ]]; then
  printf '%s\n' '--creation-test is a separate one-guest diagnostic mode'
  exit 2
fi
if [[ "$native_image" == true ]]; then
  # This builds a new image only. Existing cloud images and /data volumes stay intact.
  /usr/bin/python3 "$project_root/tools/prepare-native-image.py"
  /usr/bin/python3 "$project_root/tools/build-native-image.py"
fi
/usr/bin/python3 - "$project_root" <<'PY'
import ast,datetime,fcntl,json,os,pathlib,shlex,signal,sqlite3,subprocess,sys,time,urllib.request
root=pathlib.Path(sys.argv[1]).resolve()
service=root/'server'
state=root/'state'
state.mkdir(exist_ok=True)
maintenance=(state/'services-control.lock').open('a')
fcntl.flock(maintenance,fcntl.LOCK_EX)
python='/usr/bin/python3'
sys.path.insert(0,str(service))
from runtime_identity import capture_runtime
def request(port,path,body=None):
    req=urllib.request.Request('http://127.0.0.1:'+str(port)+path,
        data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=8) as response:return json.load(response)
def matches(actual,component):
    return isinstance(actual,dict) and actual.get('component')==component and actual.get('source_sha256')==expected[component]['source_sha256']
def command(pid):
    return subprocess.check_output(['/bin/ps','-p',str(pid),'-o','command='],text=True).strip()
def validate(pid, filename):
    error='Process identity changed; no processes were stopped'
    if not isinstance(pid,int) or pid<=1:raise RuntimeError(error)
    argv=shlex.split(command(pid))
    if len(argv)<2 or not pathlib.Path(argv[0]).name.lower().startswith('python'):raise RuntimeError(error)
    # A service may have been started from the project root with a relative
    # script name. Resolve it using the actual process cwd, never the caller's.
    lines=subprocess.check_output(['/usr/sbin/lsof','-a','-p',str(pid),'-d','cwd','-Fn'],text=True)
    dirs=[pathlib.Path(line[1:]) for line in lines.splitlines() if line.startswith('n/')]
    if len(dirs)!=1 or (dirs[0]/argv[1]).resolve()!=(service/filename).resolve():raise RuntimeError(error)
    if filename=='server.py':
        for flag,expected in [('--state',state/'linux-runtime'),('--socket',root/'outputs/kiloray-vm/a/sock/docker.sock')]:
            if argv.count(flag)!=1 or argv[-1]==flag or (dirs[0]/argv[argv.index(flag)+1]).resolve()!=expected.resolve():
                raise RuntimeError(error)
    os.kill(pid,0)
def alive(pid):
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
def stop(pid, sig, deadline=120):
    os.kill(pid,sig);end=time.monotonic()+deadline
    while alive(pid) and time.monotonic()<end:time.sleep(.2)
    if alive(pid):raise RuntimeError('Owned service is still draining; it was not forcibly killed')
result=subprocess.run(['/usr/sbin/lsof','-t','-nP','-iTCP:18194','-sTCP:LISTEN'],capture_output=True,text=True)
pids={int(x) for x in result.stdout.split()}
if len(pids)!=1:raise RuntimeError('Expected exactly one existing local control API')
api=pids.pop();validate(api,'server.py')
manager=json.loads((state/'host-services.json').read_text())['pid'];validate(manager,'host_services.py')
# Complete preflight before stopping anything. These checks never modify Android guests.
socket=root/'outputs/kiloray-vm/a/sock/docker.sock'
if not socket.exists():raise RuntimeError('Isolated Linux Docker socket is missing; no services were stopped')
for source in service.glob('*.py'):ast.parse(source.read_text(),filename=str(source))
expected={component:capture_runtime(component) for component in ('control','gateway','manager')}
before=request(18194,'/container_api/v1/get_db',{})
if before.get('code')!=200 or not isinstance(before.get('data',{}).get('list'),list):
    raise RuntimeError('Original cloud inventory unavailable; no services were stopped')
original={(row['db_id'],row['created']) for row in before['data']['list']}
# Back up SQLite through SQLite's API, including all committed WAL changes.
backup=state/'upgrades'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S');backup.mkdir(parents=True)
for relative in ['linux-runtime/state.sqlite','stream-ports.sqlite']:
    source=state/relative
    if source.exists():
        with sqlite3.connect('file:'+str(source)+'?mode=ro',uri=True) as src:
            with sqlite3.connect(str(backup/(source.parent.name+'-'+source.name))) as dst:src.backup(dst)
for relative in ['compat-host-id','linux-runtime/images.json','host-services.json']:
    source=state/relative
    if source.exists():(backup/source.name).write_bytes(source.read_bytes())
print('1/3 State snapshots saved; stopping only the owned API and media manager',flush=True)
(backup/'expected-runtime.json').write_text(json.dumps(expected,indent=2))
stop(manager,signal.SIGTERM)
stop(api,signal.SIGINT)
logs=state/'logs';logs.mkdir(exist_ok=True)
with (logs/'control-api.log').open('ab',buffering=0) as log:
    child=subprocess.Popen([python,str(service/'server.py'),'--android-runtime','--port','18194',
       '--state',str(state/'linux-runtime'),'--socket',str(socket)],stdin=subprocess.DEVNULL,
       stdout=log,stderr=log,start_new_session=True,close_fds=True)
end=time.monotonic()+30
while True:
    if child.poll() is not None:raise RuntimeError('Control API exited; inspect control-api.log')
    try:
        with urllib.request.urlopen('http://127.0.0.1:18194/v1/heartbeat',timeout=3) as response:r=json.load(response)
        runtime=request(18194,'/api/runtime')
        if r['code']==200 and r['data']['docker_status'] and matches(runtime.get('data'),'control'):break
    except (OSError,ValueError,KeyError):pass
    if time.monotonic()>end:raise RuntimeError('New API is not ready; existing Android data is retained')
    time.sleep(.3)
print('2/3 New control API is ready',flush=True)
subprocess.run([python,str(service/'host_services.py'),'--upstream','http://127.0.0.1:18194',
                '--auto-lan','--daemon'],check=True)
end=time.monotonic()+30
while True:
    try:
        version=request(18182,'/replica/version')['data']
        manager_status=json.loads((state/'host-services.json').read_text())
        if (matches(version.get('runtime'),'gateway') and matches(version.get('upstream_runtime'),'control')
                and matches(manager_status.get('runtime'),'manager')):break
    except (OSError,ValueError,KeyError):pass
    if time.monotonic()>end:raise RuntimeError('Gateway runtime upgrade not verified; Android data is retained')
    time.sleep(.3)
after=request(18182,'/container_api/v1/get_db',{})
if after.get('code')!=200:raise RuntimeError('Upgraded inventory unavailable')
current={(row['db_id'],row['created']) for row in after['data']['list']}
if not original.issubset(current):raise RuntimeError('Original cloud identity missing or changed; inspect saved snapshots')
receipt={'verified_at':datetime.datetime.now().isoformat(),'runtime_verified':True,
    'original_clouds_preserved':len(original),'cloud_ids_and_generations_preserved':True,
    'runtime':version,'manager_runtime':manager_status['runtime'],'complete_replica':False}
(backup/'upgrade-verification.json').write_text(json.dumps(receipt,indent=2))
print('3/3 Actual control API, gateway and manager versions verified; original cloud identities preserved',flush=True)
print('State snapshots: '+str(backup),flush=True)
PY
/usr/bin/python3 "$project_root/tools/verify-creation-config.py"
if [[ "$interfaces_only" == true ]]; then
  printf '%s\n' '接口升级和创建选项核验已完成；本次没有创建、删除或重置云机。请重新打开客户端创建窗口。'
  exit 0
fi
if [[ "$creation_test" == true ]]; then
  /usr/bin/python3 "$project_root/tools/verify-creation-workflow.py" --basic-image
  exit 0
fi
/usr/bin/python3 "$project_root/tools/verify-delete-api.py"
if [[ "$native_image" == true ]]; then
  # One newly created acceptance cloud is retained for inspection in the desktop client.
  /usr/bin/python3 "$project_root/tools/verify-native-image.py" --create
fi
if [[ "$backup_test" == true ]]; then
  # Two NEW, stopped empty guests only; preserved for inspection. No Android boot.
  /usr/bin/python3 "$project_root/tools/verify-backup-api.py"
fi
if [[ "$workflow_test" == true ]]; then
  # One NEW empty guest using the desktop client's ADI/create/ROM APIs.
  /usr/bin/python3 "$project_root/tools/verify-creation-workflow.py"
fi
