# NixOS module: VGet backend (FastAPI + yt-dlp) as a system service.
# Imported by flake.nix as nixosModules.default. See nix/README.md.
# The default package is VGet's own flake build (pinned nixpkgs-unstable).
# Hosts may still override services.vget-backend.package.
# autoUpdateYtDlp overlays a newer PyPI yt-dlp under the service state dir
# without rebuilding NixOS; Python and pip come from VGet's nixpkgs-unstable.
{ self, nixpkgs }:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.vget-backend;
  system = pkgs.stdenv.hostPlatform.system;
  vgetPkgs = nixpkgs.legacyPackages.${system};
  python = vgetPkgs.python312.withPackages (ps: [ ps.pip ]);
  updateScript = vgetPkgs.writeShellApplication {
    name = "vget-yt-dlp-update";
    runtimeInputs = [
      python
      vgetPkgs.coreutils
      vgetPkgs.findutils
      vgetPkgs.systemd
    ];
    text = ''
      dir=${lib.escapeShellArg cfg.autoUpdateYtDlp.dir}
      parent=$(dirname -- "$dir")
      mkdir -p -- "$parent"

      staging=""
      cleanup() {
        if [ -n "$staging" ] && [ -d "$staging" ]; then
          rm -rf -- "$staging"
        fi
      }
      trap cleanup EXIT

      staging=$(mktemp -d -- "$parent/.vget-yt-dlp-staging.XXXXXX")

      export HOME=/tmp
      export PIP_DISABLE_PIP_VERSION_CHECK=1
      export SSL_CERT_FILE=${vgetPkgs.cacert}/etc/ssl/certs/ca-bundle.crt
      export REQUESTS_CA_BUNDLE="$SSL_CERT_FILE"

      if ! ${python}/bin/python -m pip install \
          --no-deps --upgrade --no-compile --target "$staging" yt-dlp; then
        echo "pip install of yt-dlp failed; leaving the existing overlay untouched" >&2
        exit 1
      fi

      if [ ! -d "$staging/yt_dlp" ]; then
        echo "pip install did not produce a yt_dlp package; leaving the existing overlay untouched" >&2
        exit 1
      fi

      new_ver=$(PYTHONPATH="$staging" ${python}/bin/python -c 'import yt_dlp.version; print(yt_dlp.version.__version__)')
      old_ver=""
      if [ -d "$dir/yt_dlp" ]; then
        old_ver=$(PYTHONPATH="$dir" ${python}/bin/python -c 'import yt_dlp.version; print(yt_dlp.version.__version__)' || true)
      fi

      if [ -n "$old_ver" ] && [ "$new_ver" = "$old_ver" ]; then
        echo "yt-dlp $new_ver already active in $dir"
        exit 0
      fi

      chmod -R a+rX "$staging"
      find "$staging" -type d -exec chmod 0755 {} +

      backup=""
      if [ -e "$dir" ]; then
        backup="''${dir}.bak.$$"
        mv -- "$dir" "$backup"
      fi
      if ! mv -- "$staging" "$dir"; then
        echo "failed to activate new yt-dlp overlay" >&2
        if [ -n "$backup" ] && [ -e "$backup" ]; then
          mv -- "$backup" "$dir"
        fi
        exit 1
      fi
      staging=""
      trap - EXIT
      if [ -n "$backup" ]; then
        rm -rf -- "$backup"
      fi
      chmod 0755 "$dir"

      echo "activated yt-dlp $new_ver in $dir (was ''${old_ver:-none})"
      systemctl try-restart vget-backend.service
    '';
  };
in
{
  options.services.vget-backend = {
    enable = lib.mkEnableOption "the VGet backend API";

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.vget-backend;
      defaultText = lib.literalExpression "vget.packages.\${pkgs.stdenv.hostPlatform.system}.vget-backend";
      description = ''
        Backend package (Python env + ffmpeg + deno on PATH).
        Defaults to VGet's flake package built from its pinned nixpkgs-unstable,
        so yt-dlp stays current even when the consuming host tracks a stable
        NixOS channel. Override this option to supply a different package.
      '';
    };

    listenAddress = lib.mkOption {
      type = lib.types.str;
      default = "127.0.0.1";
      description = ''
        Address to listen on. Keep the default 127.0.0.1 for the production
        layout: the backend runs on web01 and nginx there proxies
        api.bitrail.com/vget/ to http://127.0.0.1:8077/ over loopback, so the
        port is never reachable from the network. Only set a LAN address if a
        proxy on another host must reach it, and keep devAuthBypass = false then.
      '';
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8077;
      description = "TCP port to listen on.";
    };

    rootPath = lib.mkOption {
      type = lib.types.str;
      default = "/vget";
      description = ''
        Public path prefix that the reverse proxy strips (VGET_ROOT_PATH).
        "" when the backend is served at the root of its host.
      '';
    };

    environmentFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      example = "/etc/vget/backend.env";
      description = ''
        Optional file with extra auth overrides, readable by root only (mode 0400/0600),
        e.g. VGET_OIDC_ISSUER=..., VGET_OIDC_AUDIENCE=..., VGET_OIDC_ALLOWED_GROUPS=...
        Loaded by systemd, never copied into the Nix store. OIDC defaults do not
        require secrets: the backend verifies Authelia tokens via discovery/JWKS
        and /userinfo.
      '';
    };

    devAuthBypass = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        VGET_DEV_AUTH_BYPASS. true disables OIDC bearer-token checks, so every
        caller is treated as the dev user. Supported in production only when
        the backend is bound to loopback (listenAddress = "127.0.0.1", port 8077)
        and reached strictly through nginx on the same host, whose X-API-Key
        gate on api.bitrail.com is then the access control.
        Keep false if the port is reachable from anywhere else. Once the
        Flutter client sends Authelia access tokens, leave this false so the
        backend enforces group membership.
      '';
    };

    jobTtlSeconds = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 3600;
      description = "Delete finished/failed jobs this long after they end. 0 disables cleanup.";
    };

    maxFilesizeMb = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 2048;
      description = "Reject downloads larger than this (VGET_MAX_FILESIZE_MB). 0 = no limit.";
    };

    maxWorkBytes = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 8589934592; # 8 GiB
      example = 8589934592;
      description = ''
        Disk cap for the download work directory /var/lib/vget/work, in bytes
        (VGET_MAX_WORK_BYTES). Before a new download starts, if the work dir
        holds this many bytes or more, finished/failed job dirs are evicted
        oldest first until it is under the cap; if it is still at or over the
        cap (active downloads hold the space), POST /jobs answers 507
        Insufficient Storage. 0 disables the cap.
      '';
    };

    corsOrigins = lib.mkOption {
      type = lib.types.str;
      default = "*";
      description = "Comma-separated CORS origins (VGET_CORS_ORIGINS).";
    };

    oidcIssuer = lib.mkOption {
      type = lib.types.str;
      default = "https://passkey.bitrail.com";
      description = ''
        Authelia (OIDC) issuer (VGET_OIDC_ISSUER). Discovery is read from
        {issuer}/.well-known/openid-configuration; JWTs are verified with the
        issuer JWKS (RS256). Opaque Authelia 4.39 access tokens are resolved
        via /api/oidc/userinfo.
      '';
    };

    oidcAudience = lib.mkOption {
      type = lib.types.str;
      default = "vget";
      description = "Expected OIDC audience / client_id (VGET_OIDC_AUDIENCE).";
    };

    oidcAllowedGroups = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ "vget" "admins" ];
      description = ''
        Groups allowed to use VGet (VGET_OIDC_ALLOWED_GROUPS). The caller must
        belong to at least one. Authelia 4.39 exposes groups at userinfo when
        the groups scope is granted.
      '';
    };

    openFirewall = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Open the listen port in the firewall.";
    };

    extraEnvironment = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
      description = "Extra environment variables for the service.";
    };

    autoUpdateYtDlp = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = ''
          Install a newer yt-dlp from PyPI on a timer and point the backend at
          it with VGET_YTDLP_DIR. The packaged nixpkgs-unstable yt-dlp remains
          the fallback when the overlay directory is missing or incomplete.
        '';
      };

      onCalendar = lib.mkOption {
        type = lib.types.str;
        default = "daily";
        description = "systemd OnCalendar= schedule for the yt-dlp updater.";
      };

      randomizedDelaySec = lib.mkOption {
        type = lib.types.str;
        default = "30m";
        description = "systemd RandomizedDelaySec= for the yt-dlp updater timer.";
      };

      dir = lib.mkOption {
        type = lib.types.str;
        default = "/var/lib/vget/yt-dlp";
        description = ''
          Directory that holds the pip --target yt-dlp overlay. Default sits
          under the backend StateDirectory (/var/lib/vget). The updater writes
          it as root with mode 0755 so the DynamicUser backend can read it.
        '';
      };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = !cfg.devAuthBypass
          || builtins.elem cfg.listenAddress [ "127.0.0.1" "::1" "localhost" ];
        message = "services.vget-backend: devAuthBypass = true is only allowed on loopback (listenAddress 127.0.0.1 or ::1), behind the nginx X-API-Key gate.";
      }
      {
        assertion = cfg.oidcIssuer != "" && cfg.oidcAudience != "";
        message = "services.vget-backend: oidcIssuer and oidcAudience must be non-empty.";
      }
    ];

    systemd.services.vget-backend = {
      description = "VGet backend API (FastAPI + yt-dlp)";
      wantedBy = [ "multi-user.target" ];
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];

      environment = {
        PYTHONUNBUFFERED = "1";
        VGET_WORK_DIR = "/var/lib/vget/work";
        VGET_ROOT_PATH = cfg.rootPath;
        VGET_DEV_AUTH_BYPASS = if cfg.devAuthBypass then "true" else "false";
        VGET_JOB_TTL_SECONDS = toString cfg.jobTtlSeconds;
        VGET_MAX_FILESIZE_MB = toString cfg.maxFilesizeMb;
        VGET_MAX_WORK_BYTES = toString cfg.maxWorkBytes;
        VGET_CORS_ORIGINS = cfg.corsOrigins;
        VGET_OIDC_ISSUER = cfg.oidcIssuer;
        VGET_OIDC_AUDIENCE = cfg.oidcAudience;
        VGET_OIDC_ALLOWED_GROUPS = lib.concatStringsSep "," cfg.oidcAllowedGroups;
        # yt-dlp cache (challenge solver etc.) under the state dir.
        XDG_CACHE_HOME = "/var/lib/vget/cache";
        HOME = "/var/lib/vget";
      } // lib.optionalAttrs cfg.autoUpdateYtDlp.enable {
        VGET_YTDLP_DIR = cfg.autoUpdateYtDlp.dir;
      } // cfg.extraEnvironment;

      serviceConfig = {
        ExecStart = "${lib.getExe cfg.package} --host ${cfg.listenAddress} --port ${toString cfg.port} --proxy-headers --forwarded-allow-ips 127.0.0.1";
        EnvironmentFile = lib.mkIf (cfg.environmentFile != null) cfg.environmentFile;

        DynamicUser = true;
        StateDirectory = "vget";
        StateDirectoryMode = "0700";
        CacheDirectory = "vget";
        WorkingDirectory = "/var/lib/vget";
        Restart = "on-failure";
        RestartSec = 3;

        # Hardening
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        CapabilityBoundingSet = "";
        RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" ];
        SystemCallArchitectures = "native";
        UMask = "0077";
        # Not set: MemoryDenyWriteExecute, because deno (V8) needs JIT memory.
      } // lib.optionalAttrs cfg.autoUpdateYtDlp.enable {
        # Overlay may live outside StateDirectory; keep it visible and read-only
        # under ProtectSystem=strict.
        ReadOnlyPaths = [ cfg.autoUpdateYtDlp.dir ];
      };
    };

    systemd.services.vget-yt-dlp-update = lib.mkIf cfg.autoUpdateYtDlp.enable {
      description = "Update the VGet yt-dlp overlay from PyPI";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = lib.getExe updateScript;
        PrivateTmp = true;
      };
    };

    systemd.timers.vget-yt-dlp-update = lib.mkIf cfg.autoUpdateYtDlp.enable {
      description = "Daily VGet yt-dlp overlay update";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.autoUpdateYtDlp.onCalendar;
        RandomizedDelaySec = cfg.autoUpdateYtDlp.randomizedDelaySec;
        Persistent = true;
      };
    };

    # Create the overlay dir before the backend starts so ReadOnlyPaths is valid
    # even on the first boot, before the updater has installed yt-dlp.
    systemd.tmpfiles.rules = lib.mkIf cfg.autoUpdateYtDlp.enable [
      "d ${cfg.autoUpdateYtDlp.dir} 0755 root root -"
    ];

    networking.firewall.allowedTCPPorts = lib.mkIf cfg.openFirewall [ cfg.port ];
  };
}
