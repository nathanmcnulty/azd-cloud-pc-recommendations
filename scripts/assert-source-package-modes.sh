#!/usr/bin/env sh
set -eu

# azd preserves Unix source file modes in the archive sent for remote build.
# Skip the local-only inputs excluded by the maintained .funcignore.
restricted=$(find . \( -type d \( -name .venv -o -name venv -o -name __pycache__ -o \
    -name .pytest_cache -o -name .python_packages -o -name tests \) \) -prune -o \
    \( -type f ! -name '.env' ! -name '.env.*' ! -name local.settings.json \
    ! -name local.settings.json.example ! -name '*.pyc' ! -name '*.pyo' ! -perm -444 -print \))

if [ -n "$restricted" ]; then
    first=$(printf '%s\n' "$restricted" | sed -n '1p')
    printf 'Function source package input must be readable by owner, group, and others: %s\n' "$first" >&2
    printf 'Use a readable source copy inside a private staging directory, then retry packaging.\n' >&2
    exit 1
fi
