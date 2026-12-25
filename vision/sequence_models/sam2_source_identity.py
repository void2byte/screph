"""Installed SAM2 source closure derived from the exact locked managed wheel.

Regenerate only from a wheel whose complete SHA-256 equals WHEEL_SHA256.
The optional compiled extension is outside this Python/YAML source receipt.
"""
from __future__ import annotations

import hashlib
from importlib import util
from pathlib import Path

UPSTREAM_COMMIT = "2b90b9f5ceec907a1c18123530e92e794ad901a4"
WHEEL_SHA256 = "59119c3f85b7c590d0e6c61ef54125262a016521bf0cc1382556baa7104ce918"
SOURCE_SHA256 = {
    'sam2/__init__.py': 'fd116e43c17587fce9d5cc7de043dd183b29e4af5c369bd09ca121ffb03755f0',
    'sam2/automatic_mask_generator.py': 'b888136cfcd40f04aedcfccf56516f778038414ba9ae2bd41b3725a04ca89cc3',
    'sam2/benchmark.py': 'eba42a58c402afb076df36a2ec83b4e184d766b0aa0d986a330b0f0ee25ed793',
    'sam2/build_sam.py': 'd962a9ebc5b65aa03a8d74159742b9993b8affb44b205ba78685db8d199dc3a7',
    'sam2/configs/sam2.1/sam2.1_hiera_b+.yaml': 'ef47e14197a65c1fd542e1862270ee851c2b15e571b2c58ceb0329d15be33769',
    'sam2/configs/sam2.1/sam2.1_hiera_l.yaml': '4c9983b04adddc5e4586c7809a4c21dd90975bccc5026aea3c22232783c18112',
    'sam2/configs/sam2.1/sam2.1_hiera_s.yaml': '592306d059a2df49898fefcb939c11abc9dfc8fd962bc77c31d132e68cb4320a',
    'sam2/configs/sam2.1/sam2.1_hiera_t.yaml': '9eb1c5e9db577925464492ccbbf6810731bcbbde31325fb8d297d78c3eb5d9dc',
    'sam2/configs/sam2.1_training/sam2.1_hiera_b+_MOSE_finetune.yaml': 'a3e2653cc96fbdde7a498da3d48e9db69d04baa9bfaab83ffde68a0022289361',
    'sam2/configs/sam2/sam2_hiera_b+.yaml': '58ae5539466e1da4b856346427a29a8f3675a0c1132ec0b81bc3911ee1775ce9',
    'sam2/configs/sam2/sam2_hiera_l.yaml': '32d7bf07be4e3717985f76052f740b90e4cfaf45588621b286de24962c2d2fd3',
    'sam2/configs/sam2/sam2_hiera_s.yaml': '03d12a4ac21f82eb1e9d5c3c831983986b05812c861b5893a02bc3bdd9ecac4e',
    'sam2/configs/sam2/sam2_hiera_t.yaml': '829706a768d641fa8644e194d1d69322af5d837b099e8731af1476227f7c5691',
    'sam2/modeling/__init__.py': '9f2c336d52111ef51bae5b4959d8941968e9e26638c681de5388c58d3080624d',
    'sam2/modeling/backbones/__init__.py': '9f2c336d52111ef51bae5b4959d8941968e9e26638c681de5388c58d3080624d',
    'sam2/modeling/backbones/hieradet.py': 'e793e2a2545cf4e2dedcd0d0654e6cd6b118179d94d5a5eeffa29b7cb6b96fd0',
    'sam2/modeling/backbones/image_encoder.py': '5920c2ad317cebad34a747f10426ece14303b59a813ae79c5e95dc6b5d171663',
    'sam2/modeling/backbones/utils.py': '967625e0701b240c0169574845bc18e61e18a41c128198239363bc8b96fdc662',
    'sam2/modeling/memory_attention.py': '4c82b71c2cd518011cdb4341c75f18e6b8b6de411de96e4aec424bfe9ed9a0be',
    'sam2/modeling/memory_encoder.py': '2803cd030e6a067978f272cb35c24b0690b1e7eecb51fdbd224a74cab6f31e3f',
    'sam2/modeling/position_encoding.py': 'e19abfd3a2758755d9182cf0355bdfa28b6db61851e31546fefee9ca27f27ebf',
    'sam2/modeling/sam/__init__.py': '9f2c336d52111ef51bae5b4959d8941968e9e26638c681de5388c58d3080624d',
    'sam2/modeling/sam/mask_decoder.py': 'b53d185daee38021270aa57f607281418b5544bfe549d91abd6dbcea48420432',
    'sam2/modeling/sam/prompt_encoder.py': '4dd05bad47c1b0a16cc6f4c095b877433e7d96f80160dc06f4b7f9559b0c3b3b',
    'sam2/modeling/sam/transformer.py': '47f32206d8286c0538ed789273e607214a3e41892d3c907a8e7a6cfdd4240ca0',
    'sam2/modeling/sam2_base.py': '5ac8be9a6e9935d2f4ee6efa1edff87915aa7cdd7da1207e1be21af6462093f2',
    'sam2/modeling/sam2_utils.py': '74175905345361fe8fd2bbf3aecd772552b5b1c68b6cf5081953230c8fd82c10',
    'sam2/sam2_hiera_b+.yaml': '212887bd5b1d90c07a3439a911593ec6ec8a586cce0b12799f1ebec38bbe401d',
    'sam2/sam2_hiera_l.yaml': '0e313563f8f467c382c81192a0e2aff4624dda2b23218f1a78df30ebe4b4eb1a',
    'sam2/sam2_hiera_s.yaml': '6fff1ab952d4ff7bc4bf8bb480f6283bcf12a763057f5bb697b25151a20f7608',
    'sam2/sam2_hiera_t.yaml': '4ba0a249a1da9a6cc4070d47894808f206f67249d0c6fda21c6280af692dd77e',
    'sam2/sam2_image_predictor.py': 'edd7281ec91bea1c5c9ee498b09c823b534fe31e36fc3dfbe7696e6d7a216bef',
    'sam2/sam2_video_predictor.py': '1e2de167d91974e96de21b51237e20f1a30f9b37fae706c854974386b4800d50',
    'sam2/sam2_video_predictor_legacy.py': 'ec0992b44ac2bdc3db0f0693e94b15e3e813e30ab5f3f57f878857043161e1d4',
    'sam2/utils/__init__.py': '9f2c336d52111ef51bae5b4959d8941968e9e26638c681de5388c58d3080624d',
    'sam2/utils/amg.py': '15649a414e87d38b2863f8408b16be1e1c16b2c4f9faef154e108d81f194e438',
    'sam2/utils/misc.py': 'ff2d441d16cedd6cc50a4bcdcbff29a1cb4d46d40c1123c3a471f265bbed3b0e',
    'sam2/utils/transforms.py': 'c200d1931d501ea70cd73a84128dfa20f92b3f1f4e2d74760d032410fda0d0be',
}


def verify_sam2_source(distribution, *, expected_hashes=None, import_origin=None):
    """Prove installed finite source identity before importing executable SAM2."""
    if distribution.version != "1.0":
        raise RuntimeError("managed SAM2 version is incompatible")
    hashes = SOURCE_SHA256 if expected_hashes is None else expected_hashes
    package = Path(distribution.locate_file("sam2"))
    if package.is_symlink() or not package.is_dir():
        raise RuntimeError("managed SAM2 package source is unavailable")
    actual = set()
    for path in package.rglob("*"):
        if path.suffix in {".py", ".yaml", ".yml"}:
            if path.is_symlink() or not path.is_file():
                raise RuntimeError("managed SAM2 source has an unsafe file identity")
            actual.add("sam2/" + path.relative_to(package).as_posix())
    if actual != set(hashes):
        raise RuntimeError("managed SAM2 source closure is incompatible")
    for name, expected in hashes.items():
        path = Path(distribution.locate_file(name))
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError("managed SAM2 source digest is incompatible")
    if import_origin is None:
        spec = util.find_spec("sam2")
        import_origin = spec.origin if spec is not None else None
    if import_origin is None or Path(import_origin).absolute() != (package / "__init__.py").absolute():
        raise RuntimeError("managed SAM2 import does not use its verified distribution")
    return {"upstream_commit": UPSTREAM_COMMIT, "wheel_sha256": WHEEL_SHA256,
            "verified_source_files": len(hashes)}
