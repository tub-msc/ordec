# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

# VACASK with the Cadnip foreign netlist parsers, which read the ngspice
# model files of sky130 unchanged (include "..." lang=ngspice, see
# ordec.lib.sky130). Follows the nixpkgs package of the same version, which
# is built without the parsers.
#
# The parsers (NetlistParse.rs) come without Cargo.lock; netlistparse-Cargo.lock
# was made with "cargo generate-lockfile" and "cargo update -p cxx --precise
# <version of pkgs.cxx-rs>", so that Corrosion uses the cxxbridge of nixpkgs
# instead of building one (which would need network access).
{ pkgs, lib, openvaf, openvaf-runtime }:
let
  netlistparse = pkgs.runCommand "netlistparse-rs-src" {
    src = pkgs.fetchFromGitHub {
      owner = "NyanCAD";
      repo = "NetlistParse.rs";
      # The revision pinned by VACASK's CMakeLists.txt.
      rev = "78c1737a7f4a9239ab445ed491aedc622c0fab53";
      hash = "sha256-AUcdTsHSBQT5mHYGvvjo3f3q0enIA2v5Np140B27KDU=";
    };
  } ''
    cp -r $src $out
    chmod u+w $out
    cp ${./netlistparse-Cargo.lock} $out/Cargo.lock
  '';
  corrosion = pkgs.fetchFromGitHub {
    owner = "corrosion-rs";
    repo = "corrosion";
    # The version pinned by VACASK's CMakeLists.txt.
    rev = "v0.5.1";
    hash = "sha256-/Xq0SKaKuOgrMXbgw+Aa59NEnU1mPQhARoh7EqV01K8=";
  };
  cargoVendor = pkgs.rustPlatform.importCargoLock {
    lockFile = ./netlistparse-Cargo.lock;
  };
in
pkgs.stdenv.mkDerivation (finalAttrs: {
  pname = "vacask";
  version = "0.3.4";
  # Keeps "--target_cpu generic" in OPENVAF_OPTIONS one argument.
  __structuredAttrs = true;

  src = pkgs.fetchgit {
    url = "https://codeberg.org/arpadbuermen/VACASK.git";
    tag = "_${finalAttrs.version}";
    hash = "sha256-lJLJr6nk3po2T7zzrFmTI+9iEjSYpSSS8haVO+3QDGE=";
  };

  # The OpenVAF of nixpkgs (24.0.1) crashes on the ideal transmission line
  # model, which ORDeC does not use.
  postPatch = ''
    substituteInPlace CMakeLists.txt \
      --replace-fail "Boost_USE_STATIC_LIBS ON" "Boost_USE_STATIC_LIBS OFF" \
      --replace-fail 'set(PROGRAM_VERSION "unknown")' 'set(PROGRAM_VERSION "${finalAttrs.version}")'
    sed -i '/"tline_ideal.va"/d' devices/CMakeLists.txt
  '';

  nativeBuildInputs = with pkgs; [
    bison boost188.dev cmake flex openvaf makeWrapper
    (python3.withPackages (ps: [ ps.numpy ps.scipy ]))
    cargo rustc cxx-rs
  ];
  buildInputs = with pkgs; [ boost188 openblasCompat suitesparse tomlplusplus ];

  cmakeFlags = [
    (lib.cmakeFeature "FLEX_INCLUDE_DIR" "${pkgs.flex}/include")
    (lib.cmakeFeature "TOMLPP_DIR" "${pkgs.tomlplusplus}")
    # Device models for any x86_64 CPU (see pdk-ihp-sg13g2 in flake.nix).
    (lib.cmakeFeature "OPENVAF_OPTIONS" "--target_cpu generic")
    (lib.cmakeBool "CADNIP_PARSERS" true)
    # FetchContent would clone Corrosion; the same version from the store.
    (lib.cmakeFeature "FETCHCONTENT_SOURCE_DIR_CORROSION" "${corrosion}")
  ];

  # Cargo (run by Corrosion) takes the crates from the vendor directory. The
  # parsers are copied to a writable directory: a build script writes into
  # their source.
  preConfigure = ''
    cp -r ${netlistparse} $TMPDIR/netlistparse
    chmod -R u+w $TMPDIR/netlistparse
    appendToVar cmakeFlags "-DNETLIST_RS_DIR=$TMPDIR/netlistparse"
    export CARGO_HOME=$TMPDIR/cargo-home CARGO_NET_OFFLINE=true
    mkdir -p $CARGO_HOME
    cat > $CARGO_HOME/config.toml <<EOF
    [source.crates-io]
    replace-with = "vendored-sources"
    [source.vendored-sources]
    directory = "${cargoVendor}"
    EOF
  '';

  # VACASK compiles behavioral devices (e.g. the behavioral resistors of the
  # sky130 models) with OpenVAF at run time.
  postFixup = ''
    wrapProgram $out/bin/vacask --prefix PATH : ${openvaf-runtime}/bin
  '';

  meta = {
    description = "Analog circuit simulator";
    homepage = "https://codeberg.org/arpadbuermen/VACASK";
    mainProgram = "vacask";
    license = lib.licenses.agpl3Plus;
    platforms = lib.platforms.linux;
  };
})
