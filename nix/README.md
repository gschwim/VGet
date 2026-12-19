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
  built from VGet's pinned nixpkgs-unstable — not from the consuming host's
  `pkgs`. That package puts ffmpeg and deno on PATH. deno is the JavaScript
  runtime yt-dlp uses for YouTube. Override `services.vget-backend.package` to
  supply a different build.
- Sets `VGET_ROOT_PATH`, `VGET_DEV_AUTH_BYPASS` (default false), OIDC issuer /
  audience / allowed groups, TTL, max file size, the work-dir disk cap
  (`VGET_MAX_WORK_BYTES`, default 8 GiB), CORS.
- Hardening: NoNewPrivileges, ProtectSystem=strict, ProtectHome, PrivateTmp,
  empty capability set, restricted address families. MemoryDenyWriteExecute is
  deliberately not set because deno's V8 needs JIT memory.

## Keeping yt-dlp current

YouTube breaks old yt-dlp versions, so the backend needs regular updates.

yt-dlp is taken from VGet's flake nixpkgs (nixpkgs-unstable), together with the
other Python dependencies. The NixOS module defaults `services.vget-backend.package`
to that flake package, so a host on nixos-25.11 still gets the unstable yt-dlp
instead of rebuilding from the host's older pkgs. To update:

```
nix flake update nixpkgs     # in the VGet repo, commit flake.lock
# then rebuild/redeploy the host
```

Tradeoff:

- **nixpkgs yt-dlp (chosen).** Declarative, reproducible, rolls back with the
  system, no network access at runtime, no writable code. nixpkgs-unstable
  usually picks up yt-dlp releases within days. The cost: bumping nixpkgs also
  moves Python, ffmpeg and deno, which can mean a bigger rebuild.
- **Separate yt-dlp flake input** (e.g. `github:yt-dlp/yt-dlp`, `flake = false`)
  built as a Python package. Lets yt-dlp move without moving the rest of
  nixpkgs, at the cost of packaging it ourselves and tracking its build deps.
  Worth doing if nixpkgs ever lags behind a YouTube breakage.
- **Runtime self-update** (`yt-dlp -U`, or pip in a venv, as the test instance
  does). Always newest, but mutates the service outside Nix, breaks rollback and
  needs write access, so it does not fit a hardened DynamicUser service.

A timer is not added: there is nothing to update at runtime in this model.
If yt-dlp has to move alone, override the package on the host:

```nix
services.vget-backend.package = pkgs.python312.pkgs.callPackage ... # or override
```

The default remains VGet's flake package until that option is set.

The package version is the yt-dlp version it bundles, so
`nix eval .#packages.x86_64-linux.default.yt-dlp-version` shows it.
