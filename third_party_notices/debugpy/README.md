# debugpy 1.8.22

The unmodified upstream wheel is used by a separate DAP adapter in the managed
codegen.runtime; the main process does not import debugpy. Source project:
https://github.com/microsoft/debugpy, release https://pypi.org/project/debugpy/1.8.22/.
Checked 2026-10-27. Windows CPython312 wheel SHA256:
371a4ba4a5975eb958393903f3254cf983da7b1c7c178b3f987ee427f42515e3.

LICENSE.txt and ThirdPartyNotices.txt are copied unchanged from this wheel.
Metadata states MIT, but the vendored PyDev.Debugger has EPL-1.0. The upstream
notice describes the included sources and an additional way to obtain them;
the wheel contains Python/C/C++/Cython sources together with native modules. On
delivery, keep the full wheel, notices and source materials; do not remove them
as supposedly unnecessary files. The nested Python/Apache/MIT/BSD notices are also kept.

The overall inventory remains the generated dependencies/payload-manifest.json and SBOM
in prepare_ifw_packages.ps1. Checking the metadata alone does not confirm
fulfillment of the obligations of all nested licenses; a full release/installed pack was
not qualified or published by this task.
