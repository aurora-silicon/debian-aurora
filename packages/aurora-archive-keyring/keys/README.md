# Archive keys

`aurora-debian-archive.asc` is the armored public half of the key that signs Aurora's Debian testing package repository, and `../../../keys/fingerprint.txt` its fingerprint; `scripts/sign-repository.py --production` signs only with that key. While a key is being replaced, one more file is here: `aurora-debian-archive-next.asc` before the switch, `aurora-debian-archive-previous.asc` after it. `aurora-archive-keyring` ships every key in this directory, so installed systems trust each of them, and the publication checks (`scripts/archive-keyring`) accept a snapshot signed by any of them.

The committed key is the production **Aurora Debian Archive Signing Key** (`archive@aurorasilicon.org`, fingerprint `EC1D8379B48ADD58D5C8A74E52BF31CC0019FCFE`, Ed25519, valid 5 years). debian-aurora and ubuntu-aurora share it. Its private half lives only in the protected `testing-signing` GitHub Actions environment of each repository (`DEBIAN_SIGNING_KEY` and `DEBIAN_SIGNING_PASSPHRASE` in debian-aurora, `UBUNTU_SIGNING_KEY` and `UBUNTU_SIGNING_PASSPHRASE` in ubuntu-aurora) and the Owner's private backup.

## Replacing the key

apt takes a new key only from a package it can still verify with the old one. A system that has not installed the new keyring when the signing key changes can no longer update. So the order matters, and each step is published before the next one starts. Do every step in debian-aurora and in ubuntu-aurora; one key for each is better than a new shared one.

1. **Ship the new public key; the old key signs.** Create the new key pair outside the repositories. Add its public half as `aurora-debian-archive-next.asc` and raise `aurora-archive-keyring`'s version. Leave `aurora-debian-archive.asc`, `keys/fingerprint.txt` and the environment secrets as they are. Publish, on every channel that is served.
2. **Wait.** Build new images and have the installer offer them on every channel: an image from before step 1 trusts only the old key, and so does every system installed from it until it updates. Then leave installed systems months, not days, to update, and announce the date of the switch.
3. **Switch.** In one pull request rename `aurora-debian-archive.asc` to `aurora-debian-archive-previous.asc` and `aurora-debian-archive-next.asc` to `aurora-debian-archive.asc`, put the new fingerprint in `keys/fingerprint.txt`, and raise the package's version. Update the two environment secrets when it merges: until both have changed, publication stops with an error and the site stays as it is. The daily run signs again within a day; a Release file is valid for seven.
4. **Remove the old key**, once no channel serves a snapshot that only the old key signed and step 2's wait has passed again: delete `aurora-debian-archive-previous.asc` and raise the version. Systems stop trusting the old key when they install that version. Then delete the old private key.

A system that missed the switch reports that the repository is not signed. Its owner installs the current `aurora-archive-keyring` package by hand, after comparing its key's fingerprint with the one published in this repository.

If the private key has leaked, do not wait: remove the secret, do steps 1 and 3 together, and announce the manual step above, because no installed system can take the new key safely from a repository the old one still signs.

`development.asc` exists only in a local checkout: `scripts/dev-signing-key` writes it, for images that are built and tested locally and never published. It is ignored by git, and `scripts/sign-repository.py --production` refuses to publish a keyring that contains it.
