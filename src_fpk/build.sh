#!/bin/sh
set -e
cd "$(dirname "$0")/syncchecksum"
fnpack build --nosign
