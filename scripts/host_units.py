"""User-unit writer for the board and cleanup host timers."""
import os
from pathlib import Path
import subprocess
import tempfile


def quoted(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace(
        '%', '%%').replace('\n', '\\n').replace('\r', '\\r') + '"'


def write_units(directory, script, unit, schedule, timeout, enable=True):
    directory = Path(directory).expanduser().resolve()
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'systemd/user'
    config.mkdir(parents=True, exist_ok=True)
    command = quoted(str(directory / 'scripts' / script).replace('$', '$$'))
    service = (
        f'[Unit]\nDescription=vstack {script}\n\n[Service]\nType=oneshot\n'
        + 'Environment=' + quoted(f'PATH=/usr/local/bin:/usr/bin:/bin:{Path.home()}/.local/bin') + '\n'
        + f'ExecStart={command} --apply\nCPUQuota=50%\nMemoryMax=512M\nTimeoutStartSec={timeout}\n')
    timer = (f'[Unit]\nDescription=vstack {script} timer\n\n[Timer]\n{schedule}\n'
             f'Unit={unit}.service\n\n[Install]\nWantedBy=timers.target\n')
    for suffix, content in (('service', service), ('timer', timer)):
        target = config / f'{unit}.{suffix}'
        with tempfile.NamedTemporaryFile(mode='w', dir=config, delete=False) as out:
            out.write(content)
        os.replace(out.name, target)
    if enable:
        runtime = f'/run/user/{os.getuid()}'
        env = {**os.environ, 'XDG_RUNTIME_DIR': runtime,
               'DBUS_SESSION_BUS_ADDRESS': f'unix:path={runtime}/bus'}
        for args in (('daemon-reload',), ('enable', '--now', f'{unit}.timer')):
            try:
                result = subprocess.run(['systemctl', '--user', *args], env=env,
                                        capture_output=True, text=True, timeout=30)
                if result.returncode:
                    print(f'{unit}: systemctl {args[0]} failed: {result.stderr.strip()}')
            except (OSError, subprocess.SubprocessError) as error:
                print(f'{unit}: systemctl unavailable: {error}')
    return 0
