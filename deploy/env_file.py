"""Read local deployment settings and prepare a server-only dotenv file."""
import os
import sys
from pathlib import Path

from dotenv import dotenv_values
from dotenv.parser import parse_stream

LOCAL_KEYS = (
    'DEPLOY_EC2_HOST',
    'DEPLOY_EC2_USER',
    'DEPLOY_EC2_SSH_KEY',
    'DEPLOY_EC2_HOST_KEY_SHA256',
)


def deployment_settings(path):
    values = dotenv_values(path, interpolate=False)
    settings = []
    for key in LOCAL_KEYS:
        value = values.get(key)
        if not value or '\n' in value or '\r' in value:
            raise ValueError(f'Set {key} in the local .env file.')
        if key == 'DEPLOY_EC2_SSH_KEY':
            value = os.path.expanduser(value)
        settings.append(value)
    return settings


def write_server_env(source, destination):
    with Path(source).open(encoding='utf-8') as src, Path(destination).open('w', encoding='utf-8') as dst:
        for binding in parse_stream(src):
            if binding.error:
                raise ValueError('The .env file contains an invalid line; server configuration was not uploaded.')
            if not (binding.key and binding.key.startswith('DEPLOY_')):
                dst.write(binding.original.string)


def main():
    try:
        if len(sys.argv) == 3 and sys.argv[1] == 'config':
            print('\n'.join(deployment_settings(sys.argv[2])))
        elif len(sys.argv) == 4 and sys.argv[1] == 'server':
            write_server_env(sys.argv[2], sys.argv[3])
        else:
            raise ValueError('Invalid env-file command.')
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == '__main__':
    main()
