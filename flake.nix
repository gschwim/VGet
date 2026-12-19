{
  description = "VGet — Flutter clients + yt-dlp backend";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    let
      # The backend package for one nixpkgs instance.
      mkBackend = pkgs:
        let
          py = pkgs.python312;
          # yt-dlp comes from the same nixpkgs as everything else. nixpkgs-unstable
          # tracks yt-dlp releases within days, and yt-dlp needs to stay current
          # for YouTube. To update it, run `nix flake update nixpkgs` and rebuild.
          # To move yt-dlp alone, override this package (see nix/README.md).
          pythonEnv = py.withPackages (ps: [
            ps.fastapi
            ps.uvicorn
            ps.yt-dlp
            ps.requests
            ps.pyjwt
            ps.cryptography
            ps.pydantic
            ps.pydantic-settings
          ]);
        in
        pkgs.stdenvNoCC.mkDerivation {
          pname = "vget-backend";
          version = pkgs.python312Packages.yt-dlp.version; # tracks the bundled yt-dlp
          src = ./backend;
          nativeBuildInputs = [ pkgs.makeWrapper ];
          dontBuild = true;
          installPhase = ''
            runHook preInstall
            mkdir -p $out/lib/vget $out/bin
            cp -r app $out/lib/vget/
            find $out/lib/vget -name __pycache__ -prune -exec rm -rf {} +
            makeWrapper ${pythonEnv}/bin/python $out/bin/vget-backend \
              --add-flags "-m uvicorn app.main:app" \
              --prefix PYTHONPATH : $out/lib/vget \
              --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.ffmpeg pkgs.deno ]} \
              --set-default VGET_WORK_DIR /var/lib/vget
            runHook postInstall
          '';
          passthru = { inherit pythonEnv; yt-dlp-version = pkgs.python312Packages.yt-dlp.version; };
          meta.mainProgram = "vget-backend";
        };
    in
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
      in
      {
        packages = {
          vget-backend = mkBackend pkgs;
          default = self.packages.${system}.vget-backend;
        };

        checks.backend-tests =
          let b = self.packages.${system}.vget-backend; in
          b.pythonEnv.pkgs.pytestCheckHook.overrideAttrs (_: {
            pname = "vget-backend-tests";
            inherit (b) version;
            src = ./backend;
            nativeCheckInputs = [ b.pythonEnv pkgs.deno pkgs.ffmpeg ] ++ (b.pythonEnv.pkgs.pytestCheckHook.nativeCheckInputs or [ ])
              ++ [ b.pythonEnv.pkgs.httpx ];
            dontBuild = true;
            dontInstall = true;
            # deno must be on PATH for yt-dlp, as in the service.
            preCheck = ''
              export HOME=$TMPDIR
            '';
          });

        devShells = {
          # Backend: FastAPI + yt-dlp + ffmpeg + deno (yt-dlp's JS runtime for YouTube)
          backend = pkgs.mkShell {
            buildInputs = with pkgs; [
              python312
              python312.pkgs.pip
              python312.pkgs.virtualenv
              python312.pkgs.pytest
              python312.pkgs.httpx
              ffmpeg
              deno
            ];
            shellHook = ''
              echo "VGet backend shell (Python $(python --version 2>&1 | cut -d' ' -f2), deno $(deno --version | head -1 | cut -d' ' -f2))"
              if [ ! -d backend/.venv ]; then
                python -m venv backend/.venv
              fi
              source backend/.venv/bin/activate
              echo "venv active — run: pip install -r backend/requirements.txt"
            '';
          };

          # Flutter client: desktop (macOS) + web + mobile toolchains
          flutter = pkgs.mkShell {
            buildInputs = with pkgs; [
              flutter
              cocoapods
              jdk17
            ];
            shellHook = ''
              echo "VGet flutter shell"
              flutter --version 2>/dev/null || echo "run 'flutter doctor' to finish setup"
            '';
          };
        };
      })
    // {
      nixosModules.default = import ./nix/module.nix { inherit self mkBackend; };
      nixosModules.vget-backend = self.nixosModules.default;
    };
}
