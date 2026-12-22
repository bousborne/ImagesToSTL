#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p .build
swiftc -O -parse-as-library -module-cache-path .build/module-cache native/Capture.swift -o .build/imagestostl-capture
.build/imagestostl-capture --check
printf '%s\n' 'Object Capture is ready.'
