.. _dev_setup:

Development setup
=================

To just try out ORDeC, the Docker image or ``nix run`` from the Readme is enough. This page sets up a repository checkout for development.

.. _nix_setup:

Setup with Nix (recommended)
----------------------------

*flake.nix* provides everything needed for development: Ngspice, VACASK, KLayout, Magic, Yosys, OpenVAF (as ``openvaf-r``), the PDKs (SKY130, IHP-Open-PDK with compiled Verilog-A models), the Python packages including those for building the documentation, Graphviz, Node.js and Chromium. *flake.lock* pins their versions, so you get the same as the Docker image and the automated tests. It supports x86_64 Linux, including WSL2 on Windows.

1. `Install Nix <https://nixos.org/download>`_.
2. Enable flakes and the binary cache of ORDeC in */etc/nix/nix.conf* (or *~/.config/nix/nix.conf* with a single-user installation)::

       experimental-features = nix-command flakes
       extra-substituters = https://ordec.cachix.org
       extra-trusted-public-keys = ordec.cachix.org-1:vYjSnOZ3z10QWY3r6xEHibmzSXvCVsSwcLN7UmxbgbQ=

   Then restart the Nix daemon: ``sudo systemctl restart nix-daemon``. Without the cache, the first build takes one to two hours.
3. In the repository root, enter the development shell, build the C extensions (see :doc:`c_extensions`) and install the frontend dependencies::

       nix develop
       python3 setup.py build_ext --inplace
       npm ci --prefix web

   Instead of ``nix develop``, direnv can load the shell whenever you enter the checkout (see :ref:`direnv_setup`).

The shell sets the ``ORDEC_PDK_*`` variables and has ORDeC installed in editable mode, pointing to *src/* of the checkout. Entering the shell changes nothing in the checkout, so any number of shells can be open at once. The installed version is always ``0.dev0``, so ``ordec --version`` reports that. The C extensions are not under version control, so every checkout and git worktree needs the build once. A *.venv* left over from earlier versions of the shell is no longer used and can be deleted.

The shell finds the checkout through the current directory and sets ``ORDEC_CHECKOUT`` to it, so start ``nix develop`` inside it. ``ordec`` itself works on files anywhere, e.g. ``nix develop -c ordec ~/designs/my_design.ord``. Programs started outside the shell, such as an editor running ``ordec-lsp``, do not see the checkout; start them from within the shell, or use a direnv integration of the editor (see below).

.. _direnv_setup:

Loading the shell with direnv
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

With direnv_ (preferably with nix-direnv_, which caches the shell), the *.envrc* of the repository loads the development shell whenever you enter the checkout. Enable it with ``direnv allow``; this is needed once per git worktree and again after every change of *.envrc*.

.. _manual_setup:

Manual setup
------------

Without Nix, install the dependencies yourself. The commands below are for Debian.

- Install the distribution packages: ``sudo apt-get install ngspice npm python3 python3-dev build-essential chromium-driver``
- Install KLayout, and optionally Magic (tests requiring it carry the pytest marker ``magic``), Yosys (see :doc:`yosys`), OpenVAF (needed to compile the IHP models, see below) and VACASK (marker ``vacask``, see :doc:`/ref/simulators`). Debian's packages of these are too old or missing; *flake.nix* lists the versions in use.
- Install ORDeC in editable mode: ``pip3 install -e .[test]``. This also builds the C extensions (see :doc:`c_extensions`).
- For building the documentation: ``pip3 install -r docs/requirements.txt`` and Graphviz (``sudo apt-get install graphviz``)

The **SKY130 PDKs** 'sky130A' and 'sky130B' can be downloaded as follows::

    mkdir skywater
    cd skywater
    wget -q "https://github.com/efabless/volare/releases/download/sky130-fa87f8f4bbcc7255b6f0c0fb506960f531ae2392/common.tar.zst"
    echo "c7c155596a1fd1fcf6d5414dfcffcbbcf4e35b2b33160af97f4340e763c97406 common.tar.zst" | sha256sum -c
    wget -q "https://github.com/efabless/volare/releases/download/sky130-fa87f8f4bbcc7255b6f0c0fb506960f531ae2392/sky130_fd_pr.tar.zst"
    echo "41dc9098541ed3329eba4ec7f5dfd1422eb09e94b623ea1f6dc3895f9ccebf63 sky130_fd_pr.tar.zst" | sha256sum -c
    tar xf common.tar.zst
    tar xf sky130_fd_pr.tar.zst
    rm common.tar.zst sky130_fd_pr.tar.zst

Point the environment variables ``ORDEC_PDK_SKY130A`` and ``ORDEC_PDK_SKY130B`` to the *skywater/sky130A* and *skywater/sky130B* directories, for example in your *.bashrc* or *.profile*.

The **IHP Open PDK** is cloned with its submodules, which include the PCell support needed by ``tests/test_ihp130_pcells.py``. Its Verilog-A models must then be compiled with OpenVAF::

    git clone --recurse-submodules https://github.com/IHP-GmbH/IHP-Open-PDK.git
    cd IHP-Open-PDK/ihp-sg13g2/libs.tech/verilog-a/
    ./openvaf-compile-va.sh

Point ``ORDEC_PDK_IHP_SG13G2`` to the *IHP-Open-PDK/ihp-sg13g2* directory. Tests requiring this PDK carry the pytest marker ``ihp130``; ``pytest -m "not ihp130"`` runs the rest without it.


Launch webinterface
-------------------

There are three setups to run the ``ordec`` web UI:

1. **Combined frontend + backend server with regular installation:** A regular installation of ORDeC (with Nix, from PyPI or in the Docker image) includes a compiled version of the frontend (*webdist.tar*). In this case, ORDeC is started through a simple ``ordec``. This is the setup for users; see :doc:`/guides/webui_design_organization`.
2. **Editable installation or Nix development shell:** An editable installation ("develop mode", ``pip install -e``) or the Nix development shell lacks *webdist.tar*. Instead, ``ordec`` runs the Vite_ dev server of the checkout's *web/* directory (*web/dev-server.js*) as child process, listening on a Unix domain socket. ``ordec`` forwards static file requests and the websocket connections of Vite's hot module replacement (HMR) client to it. The browser uses the usual URL of ``ordec`` only, and frontend changes show up instantly. Vite's messages (e.g. on hot updates and errors in frontend code) are shown prefixed with ``vite:``. The frontend dependencies must be installed once through ``npm ci`` in the *web/* directory. Vite's dev endpoints have no authentication: listening beyond localhost (``ordec -l``) exposes them, e.g. the frontend sources, to the network.
3. **Separate frontend + backend server (fallback):** If the Vite integration of setup 2 fails, e.g. after a Vite upgrade, ``npm run dev`` in *web/* starts Vite on its own (port 5173), which acts as proxy to the backend started by ``ordec -b`` (port 8100). Use the browser only to connect to the Vite server / port.

Run tests
---------

Automated testing is very important: not only to verify new features, but also to ensure that source code changes do not break existing functionality. To run all tests, execute :code:`pytest` in the repository's root directory.

The tests run in parallel by default (pytest-xdist, up to 8 workers, see *tests/conftest.py*). Pass :code:`-n 0` to run them serially, e.g. for debugging.

Coverage measurement is off by default, as it slows down the test run noticeably. To measure it, pass the pytest-cov options explicitly, e.g.::

    pytest --cov=ordec --cov-report=html

The HTML report is written to *htmlcov/*.

Use with Jupyter
----------------

ORDeC also has some level of Jupyter integration. The provided Jupyter notebooks are in Jupytext_ format. In contrast to th default "ipynb" format, the jupytext files show up nicely in version control and prevent that cached Jupyter results fill up and add noise to the version history.

After installing Jupytext_, you can open and run the notebook **support/jupyter/JupyterExample.py** in Jupyter to see a minimal example.


.. _Jupytext: https://jupytext.readthedocs.io/
.. _myst-nb: https://myst-nb.readthedocs.io/
.. _Vite: https://vite.dev/
.. _direnv: https://direnv.net/
.. _nix-direnv: https://github.com/nix-community/nix-direnv
