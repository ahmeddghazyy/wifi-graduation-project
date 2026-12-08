#!/bin/bash
# Install GNU Radio + UHD and compile gr-foo and gr-ieee802-11 ON the ZC702 board (ARM Cortex-A9, armhf).
#
#   PYNQ v2.6 (Ubuntu 20.04, Python 3.8)  -> GNU Radio 3.8 from apt + the maint-3.8 sources
#   Ubuntu 22.04 / 24.04 armhf            -> GNU Radio 3.10 from apt + the maint-3.10 sources
#
# Run it on the board (needs internet on the board):
#   cd ~/zc702 && bash build_on_arm.sh
# Takes about 1-2 hours. Needs about 3 GB free on the SD card.
set -e
cd "$(dirname "$0")"
HERE=$PWD
JOBS=2                                  # the Zynq-7020 has 2 cores

echo "== 1/6 machine"
uname -m                                # expect armv7l
. /etc/os-release && echo "$PRETTY_NAME"
python3 --version

echo "== 2/6 swap (the board has 1 GB RAM, the C++ build needs more)"
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
fi

echo "== 3/6 which GNU Radio does this OS offer?"
sudo add-apt-repository -y universe || true
sudo apt-get update
GRVER=$(apt-cache policy gnuradio | awk '/Candidate:/{print $2}')
echo "apt offers gnuradio $GRVER"
case "$GRVER" in
  3.8*|*:3.8*)   BRANCH=3.8;  EXTRA="swig liborc-0.4-dev libboost-all-dev" ;;
  3.9*|3.10*|*:3.9*|*:3.10*) BRANCH=3.10; EXTRA="pybind11-dev python3-pybind11 libspdlog-dev libgmp-dev" ;;
  *) echo "No usable gnuradio package (got '$GRVER'). Stop."; exit 1 ;;
esac
echo "-> using the maint-$BRANCH sources"

echo "== 4/6 GNU Radio, UHD and build tools"
sudo apt-get install -y gnuradio gnuradio-dev uhd-host libuhd-dev cmake g++ git pkg-config \
     python3-numpy python3-pil liblog4cpp5-dev libsndfile1-dev $EXTRA

echo "== 5/6 compile gr-foo and gr-ieee802-11 for ARM"
mkdir -p "$HERE/build" && cd "$HERE/build"
for dir in gr-foo-maint-$BRANCH gr-ieee802-11-maint-$BRANCH; do
  rm -rf "$dir" && tar xzf "$HERE/src/$dir.tar.gz"
  mkdir -p "$dir/build" && cd "$dir/build"
  cmake -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local ..
  make -j$JOBS
  sudo make install
  sudo ldconfig
  cd "$HERE/build"
done

echo "== 6/6 Python path, network buffers, check"
if ! python3 -c "import ieee802_11, foo" 2>/dev/null; then
  PYDIR=$(dirname "$(find /usr/local/lib -type d -name ieee802_11 -path '*-packages*' | head -1)")
  echo "export PYTHONPATH=$PYDIR:\$PYTHONPATH" >> ~/.bashrc
  export PYTHONPATH=$PYDIR:$PYTHONPATH
fi
sudo sysctl -w net.core.rmem_max=33554432 net.core.wmem_max=33554432
python3 -c "import ieee802_11, foo; from gnuradio import gr; print('OK: GNU Radio', gr.version(), '+ gr-ieee802-11 + gr-foo')"
echo "Done. Connect the N210 to the board's Ethernet port, give that port 192.168.10.1/24,"
echo "then check it with:  uhd_find_devices --args addr=192.168.10.100"
