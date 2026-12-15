# Release checklist

The source installation works independently of a container registry. Publishing is a separate manual decision.

1. Review the license, account identity and disclosure policy. Check every tracked file, tag, author, committer, binary, asset and rendered screenshot. Confirm there is only intentional public history. Scan the source archive separately. Inspect Actions logs before making an existing private repository visible.
2. Run the tests and redacted history scan. Review pinned dependencies, third-party notices, base images, build context and security findings. Recheck the built image layers, environment and provenance for sensitive content.
3. On disposable Ubuntu and Debian hosts, verify install, a second setup, a different gateway, port conflict, restricted ICMP, optional notification delivery, an offline browser reload, interrupted connectivity, recovery, upgrade, backup and restore. Repeat on native arm64 including Raspberry Pi before claiming support.
4. After owner approval only, create a fresh remote. Configure branch protection, secret scanning and push protection where available, private vulnerability reporting and a protected release environment. Review Actions permissions. Confirm container package visibility separately.
5. For source distribution review the ZIP made by git archive and publish its SHA-256. For images, confirm tests passed for the exact tag. The manual release workflow requires selecting a v-prefixed tag and entering it again. It publishes collector and dashboard images to ghcr.io under the lowercase repository path with -collector and -dashboard suffixes, targeting amd64 and arm64.
6. Verify anonymous downloads and an install from the published release. Record immutable image digests, known limitations and rollback instructions in the release notes.

For prebuilt installation set IMAGE_PREFIX to ghcr.io/owner/repository and VERSION to the exact tag only after verified images are available. Run sh setup.sh to pull both images and check readiness.
