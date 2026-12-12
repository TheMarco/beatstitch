#!/bin/bash
# From a new build directory run once with ffmpeg, then with rubberband.
# $1 holds the five archives from the common source ZIP, $2 selects the tool.
set -euo pipefail
[[ "$(uname -sm)" == 'Darwin arm64' ]] || { echo "Build on an Apple Silicon Mac." >&2; exit 1; }
export MACOSX_DEPLOYMENT_TARGET=14.0
prefix="$PWD/prefix"
mkdir -p "$prefix"
export PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig"
export PKG_CONFIG_PATH="$PKG_CONFIG_LIBDIR"
export CFLAGS="-O2 -mmacosx-version-min=14.0"
export CXXFLAGS="$CFLAGS"
export LDFLAGS="-mmacosx-version-min=14.0"
archive() {
  printf '%s  %s\n' "$1" "$2" | shasum -a 256 -c -
  tar -xf "$2"
}
if [[ "$2" == ffmpeg ]]; then
  archive 3df5124d5ad3a98312ffd7ba6a9b36230e4f8a3e66d3ce0f425e336c32d216eb "$1/lame-4.0.tar.gz"
  archive 8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e "$1/ffmpeg-9.0.2.tar.xz"
  (cd lame-4.0
   ac_cv_prog_cc_c23=no CFLAGS="$CFLAGS -Wno-implicit-function-declaration" ./configure --prefix="$prefix" --disable-frontend --disable-decoder --disable-static --disable-debug
   make -j6
   make install)
  (cd ffmpeg-9.0.2
   ./configure --prefix="$prefix" --disable-autodetect --disable-network --disable-doc --disable-ffplay --enable-shared --disable-static --enable-libmp3lame --enable-gpl --enable-version3 --extra-cflags="-I$prefix/include -mmacosx-version-min=14.0" --extra-ldflags="-L$prefix/lib -mmacosx-version-min=14.0" --install-name-dir="$prefix/lib"
   make -j10
   make install)
  "$prefix/bin/ffmpeg" -version
  mkdir -p "$prefix/licenses/ffmpeg" "$prefix/licenses/lame"
  cp ffmpeg-9.0.2/COPYING* ffmpeg-9.0.2/LICENSE.md "$prefix/licenses/ffmpeg/"
  cp lame-4.0/COPYING lame-4.0/LICENSE "$prefix/licenses/lame/"
elif [[ "$2" == rubberband ]]; then
  archive 3799ca9924d3125038880367bf1468e53a1b7e3686a934f098b7e1d286cdb80e "$1/libsndfile-1.2.2.tar.xz"
  archive 16e881487f184250deb4fcb60432d7556ab12cb58caea71ef23960aec6c0405a "$1/0.2.2.tar.gz"
  archive af050313ee63bc18b35b2e064e5dce05b276aaf6d1aa2b8a82ced1fe2f8028e9 "$1/rubberband-4.0.0.tar.bz2"
  for module in libsamplerate-0.2.2 libsndfile-1.2.2; do
    cmake -S "$module" -B "$module/build-local" -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_INSTALL_NAME_DIR="$prefix/lib" -DCMAKE_BUILD_WITH_INSTALL_NAME_DIR=ON -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_DEPLOYMENT_TARGET=14.0 -DENABLE_EXTERNAL_LIBS=OFF -DENABLE_MPEG=OFF -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF -DBUILD_PROGRAMS=OFF -DBUILD_EXAMPLES=OFF -DLIBSAMPLERATE_EXAMPLES=OFF
    cmake --build "$module/build-local" -j6
    cmake --install "$module/build-local"
  done
  # Repeated R2 time-map renders must reproduce the cached waveform. The vDSP
  # backend varied on identical stereo input in the 0.2.0 arm64 release checks.
  CXXFLAGS="$CXXFLAGS -include stddef.h" meson setup rb-cli rubberband-4.0.0 --prefix="$prefix" --buildtype=release --default-library=shared -Dresampler=libsamplerate -Dfft=builtin -Dcmdline=enabled -Dtests=disabled -Dlv2=disabled -Dladspa=disabled -Dvamp=disabled -Djni=disabled
  meson compile -C rb-cli -j6
  meson install -C rb-cli
  "$prefix/bin/rubberband" --version
  for name in libsamplerate-0.2.2 libsndfile-1.2.2 rubberband-4.0.0; do
    mkdir -p "$prefix/licenses/${name%-*}"
    cp "$name/COPYING" "$prefix/licenses/${name%-*}/"
  done
else
  exit 2
fi
