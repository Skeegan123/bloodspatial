#!/bin/sh
# Blood invokes its C compiler for dependency discovery as well as
# compilation. Only the desktop adapter needs GTK's system include paths.
set -eu
compiler=${STUDIO_CC:-clang}
for source in "$@"; do
    case "$source" in
        */studio/native/linux.c)
            flags=$(pkg-config --cflags gtk+-3.0)
            # The GTK system headers are supplied as individual -I flags.
            set -f
            exec "$compiler" $flags "$@"
            ;;
    esac
done
exec "$compiler" "$@"
