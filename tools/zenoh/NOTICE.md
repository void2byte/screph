# Eclipse Zenoh Notice

The patches in this folder change Eclipse Zenoh and quote some of its lines as context:

- `bytes.patch`: `src/bytes.rs` of
  [zenoh-python](https://github.com/eclipse-zenoh/zenoh-python) 1.10.2;
- `shm-init.patch`: `common/shm/shm_context.rs` and `unicast/manager.rs` in
  `io/zenoh-transport/src` of [zenoh](https://github.com/eclipse-zenoh/zenoh),
  commit `cc839802639e3b7ebea50990f7a819fe8990b0fe`;
- `shm-release.patch`: `common/shm/shm_context.rs` in `io/zenoh-transport/src` and
  `api/client_storage/mod.rs`, `metadata/subscription.rs`, `reader.rs`,
  `watchdog/confirmator.rs` in `commons/zenoh-shm/src` of the same commit.

The Zenoh project states its terms as `EPL-2.0 OR Apache-2.0` and says that all content is
the property of the respective authors or their employers. The quoted lines keep these
terms. [LICENSE](LICENSE) is the license file of zenoh-python 1.10.2 with both texts.

The Zenoh sources are not stored here: `build.py` downloads them, applies the patches and
adds the list of changes to the `NOTICE.md` of the built package. Eclipse zenoh is
a trademark of the Eclipse Foundation.
