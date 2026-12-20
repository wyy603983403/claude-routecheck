"""CONNECT destinations shared by the desktop and CLI launchers."""

import json


ANTHROPIC_SUFFIXES = (
    "anthropic.com", "claude.ai", "claude.com", "claude.app", "claudeusercontent.com",
    "claudemcpcontent.com", "claudemcpclient.com", "claude.dev", "clau.de", "ant.dev",
    "antspace.dev",
)
OPTIONAL_HOSTS = {
    "browser-verification": ("challenges.cloudflare.com",),
    "github": ("github.com", "api.github.com", "raw.githubusercontent.com"),
    "plugins": ("registry.npmjs.org", "storage.googleapis.com"),
}
OPTIONAL_SUFFIXES = {"browser-verification": ("hcaptcha.com",)}


def destinations(features=()):
    suffixes = (*ANTHROPIC_SUFFIXES, *(domain for key in features for domain in OPTIONAL_SUFFIXES.get(key, ())))
    exact = {domain for key in features for domain in OPTIONAL_HOSTS[key]}

    def permitted(host):
        return host in exact or any(host == suffix or host.endswith("." + suffix) for suffix in suffixes)

    return permitted


if __name__ == "__main__":
    print(json.dumps({"official_suffixes": ANTHROPIC_SUFFIXES,
                      "optional_hosts": OPTIONAL_HOSTS, "optional_suffixes": OPTIONAL_SUFFIXES}, indent=2))
