# VGet backend as a NixOS service

## Use

```nix
# flake inputs: vget.url = "github:gschwim/VGet/ferb/prod-service";
{
  imports = [ inputs.vget.nixosModules.default ];

  services.vget-backend = {
    enable = true;
    listenAddress = "127.0.0.1";      # default; web01 nginx proxies /vget/ to 127.0.0.1:8077
    port = 8077;
    rootPath = "/vget";               # nginx strips /vget before proxying
    # Production: Authelia OIDC (defaults shown). Leave devAuthBypass false
    # so the backend verifies Bearer tokens and group membership.
    oidcIssuer = "https://passkey.bitrail.com";
    oidcAudience = "vget";
    oidcAllowedGroups = [ "vget" "admins" ];
    # Loopback + nginx X-API-Key only, for cutover / testing:
    # devAuthBypass = true;
    # Optional extra env overrides:
    # environmentFile = "/etc/vget/backend.env";  # root-only, mode 0600
    jobTtlSeconds = 3600;
    maxWorkBytes = 8589934592;        # default 8 GiB cap on /var/lib/vget/work; 0 disables
    # Daily PyPI yt-dlp overlay (defaults shown). Set enable = false to keep
    # only the nixpkgs-unstable yt-dlp packaged with VGet.
    autoUpdateYtDlp = {
      enable = true;
      onCalendar = "daily";
      randomizedDelaySec = "30m";
      dir = "/var/lib/vget/yt-dlp";
    };
  };
}
```

`/etc/vget/backend.env` (optional; never committed):

```
VGET_OIDC_ISSUER=https://passkey.bitrail.com
VGET_OIDC_AUDIENCE=vget
VGET_OIDC_ALLOWED_GROUPS=vget,admins
```

OIDC verification does not need a client secret: Authelia client `vget` is
public (PKCE). The backend accepts `Authorization: Bearer <access_token>`.

`devAuthBypass = true` turns the backend's own login off. It is supported in
production only on loopback: the backend listens on `127.0.0.1:8077` on web01,
and nginx on web01 requires `X-API-Key` for every api.bitrail.com request
before proxying to it. The module refuses `devAuthBypass = true` with any
non-loopback `listenAddress`.

## What the module does

- systemd service `vget-backend.service`, `DynamicUser=yes`, `StateDirectory=vget`
  (`/var/lib/vget`, mode 0700). Job files live in `/var/lib/vget/work`, the yt-dlp
  cache in `/var/lib/vget/cache`.
- Runs the `vget-backend` package (`packages.default` / `packages.vget-backend`),
  built from VGet's pinned nixpkgs-unstable. That package puts ffmpeg and deno
  on PATH. deno is the JavaScript runtime yt-dlp uses for YouTube. Override
  `services.vget-backend.package` to supply a different build.
- Sets `VGET_ROOT_PATH`, `VGET_DEV_AUTH_BYPASS` (default false), OIDC issuer /
  audience / allowed groups, TTL, max file size, the work-dir disk cap
  (`VGET_MAX_WORK_BYTES`, default 8 GiB), CORS.
- Hardening: NoNewPrivileges, ProtectSystem=strict, ProtectHome, PrivateTmp,
  empty capability set, restricted address families. MemoryDenyWriteExecute is
  deliberately not set because deno's V8 needs JIT memory.
- When `autoUpdateYtDlp.enable` is true (the default), sets `VGET_YTDLP_DIR` and
  runs `vget-yt-dlp-update.timer` so a newer PyPI yt-dlp can overlay the
  packaged one without a NixOS rebuild.

## Keeping yt-dlp current

YouTube and other sites break old yt-dlp versions, so the backend needs regular
updates. Two layers cover that:

1. **Packaged baseline.** `services.vget-backend.package` defaults to VGet's
   flake package, built from VGet's pinned nixpkgs-unstable. A host on
   nixos-25.11 therefore still starts with the unstable yt-dlp that VGet ships,
   and falls back to that copy whenever the overlay directory is missing or
   incomplete. To move the baseline:

```
nix flake update nixpkgs     # in the VGet repo, commit flake.lock
# then rebuild/redeploy the host
```

2. **Daily PyPI overlay (default on).** `services.vget-backend.autoUpdateYtDlp`
   installs a newer `yt-dlp` with VGet's nixpkgs-unstable Python/pip:

```
pip install --no-deps --upgrade --no-compile --target <staging> yt-dlp
```

   `--no-deps` keeps native extras (`brotli`, `mutagen`, `certifi`, `curl-cffi`,
   and the rest) on the Nix-provided packages. The updater swaps the overlay
   into `autoUpdateYtDlp.dir` (default `/var/lib/vget/yt-dlp`, mode 0755) only
   when `yt_dlp.version.__version__` changed, then `systemctl try-restart
   vget-backend.service`. A pip failure leaves the previous overlay untouched
   and does not restart the backend. The backend prepends `VGET_YTDLP_DIR` to
   `sys.path` when that directory contains `yt_dlp`, logs the resolved version
   and path at startup, and reports `"yt_dlp_version"` on `/healthz`.

```
curl -s http://127.0.0.1:8077/healthz
# {"ok":true,"yt_dlp_version":"..."}
```

The packaged yt-dlp version is also available as
`nix eval .#packages.x86_64-linux.default.yt-dlp-version`.

If yt-dlp has to move alone without the timer, override the package on the host:

```nix
services.vget-backend.package = pkgs.python312.pkgs.callPackage ... # or override
services.vget-backend.autoUpdateYtDlp.enable = false;
```
