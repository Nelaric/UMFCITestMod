# UMFCITestMod

The macOS TestSuite release contains three signed `.mod` files. Each file contains both native Mac targets. The workflow runs ModA's input hook, ModB's World event subscriptions, and ModC's authorization and post-hook behavior on both runners before publishing the verified bytes. `SHA256SUMS` records the exact archives used by the tests.

`Fixtures` contains the uncooked marker Blueprints authored with the framework's `AuthorAssets.py`. The workflow uses the C++ fixture sources from the pinned framework commit. Both Mac jobs Cook the same sources against the Game and base Asset Registry they built. The native Game stages stay on the runners.

Configure a read-only `UMFCI_READ_TOKEN` for the private UMFCI engine assets. Set the dedicated Ed25519 test signing key as the `MAC_TEST_PUBLISHER_KEY` secret and its raw public key as the `MAC_TEST_PUBLISHER_PUBLIC_KEY` variable. Run **Build and Verify macOS Test Mods** and rerun all jobs if a retry is needed. Each published file stays under 100 MB.
