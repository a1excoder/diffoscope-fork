#!/bin/sh

set -e

mydir=$(dirname "$0")
: ${CC:=gcc}


SRCA="${mydir}/extern_const.c"
SRCB="${mydir}/reference_to_extern.c"
${CC} -shared -o disass1.so "${SRCA}" "${SRCB}"  -fPIC
${CC} -shared -o disass2.so "${SRCA}" "${SRCB}"  -fPIC -DSAMPLE2

# Stripping is critical, without it objdump will anchor comments on
# completely different symbols
strip disass1.so disass2.so

# For manual testing
diffoscope --text-color=always disass1.so disass2.so
