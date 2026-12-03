# UMFCITestMod

The macOS workflow builds three signed `.mod` files with both native Mac targets in each. It runs ModA's input hook, ModB's World event subscriptions, and ModC's authorization and post-hook behavior on both runners before publishing the verified bytes. `SHA256SUMS` records the exact archives used by the tests.

`Fixtures` contains the uncooked marker Blueprints authored with the framework's `AuthorAssets.py`. The workflow uses the C++ fixture sources from the pinned framework commit. Both Mac jobs Cook the same sources against the Game and base Asset Registry they built. The native Game stages stay on the runners.

Install UE 5.6.1 online in Epic Games Launcher on each native Mac runner. Use the runner account for the installation so the workflow can read the Launcher registry and verify the engine version and Editor architecture. Set the repository variables `MAC_X64_RUNNER` and `MAC_ARM64_RUNNER` to the runner labels if using dedicated hosts. [Epic's Launcher installation documentation](https://dev.epicgames.com/documentation/en-us/unreal-engine/install-unreal-engine?application_version=5.6)

Set the dedicated Ed25519 test signing key as the `MAC_TEST_PUBLISHER_KEY` secret and its raw public key as the `MAC_TEST_PUBLISHER_PUBLIC_KEY` variable. Run **Build and Verify macOS Test Mods** and rerun all jobs if a retry is needed. Each published file stays under 100 MB.
