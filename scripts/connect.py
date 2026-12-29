"""Register this editable checkout in Codex and install the companion skill locally."""

import hashlib
import json
import os
import sys
import tomllib
from pathlib import Path

from kulman.storage import REPO

root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
cfg = root / "config.toml"
root.mkdir(exist_ok=True, parents=True)
key = "kulman"
exe = Path(sys.executable).absolute().as_posix()
entry = {
    "command": exe,
    "args": ["-X", "utf8", "-m", "kulman.server"],
    "startup_timeout_sec": 30.0,
    "tool_timeout_sec": 330.0,
}
# Upgrade only known, unmodified releases. Check all skills before editing config.toml.
previous = {
    "kulman/SKILL.md": {
        "655d65a7c313ea1c859742936a019768234c080f168074f88d701eee056ceaf3",
        "91592a43f8ca92817b67ac739f9a227c593c4b5d157a4ac6d390c09036fee653",
        "10f7b15069aebbebf434ebd24e377d7920793ad1ea604b9b268fb65349c532a8",
        "7fb6bbcc76d4449fe9017547bc2955c86f1dce787dcfeb7d49471b99cd855581",
        "1c5d9ded7f922902a0224f0d9dc3cb09d8e4ffd3c46ab4ebd90fb73b977df53b",
    },
    "aec-design-security-systems/SKILL.md": {
        "cc69726bf1d0c60bbddfdde4ec7f17f49861fe8f63d3ecb7ece5bc2b5de0ec24"
    },
}
for rel, previous_sha in {
    "kulman/SKILL.md": "5c26c0dfba2b609489811e7d26045c2779d631e0bd3b3752b118fc12fbfe5632",
    "aec-design-security-systems/SKILL.md": "146494e11c063f40d61eff55868f34b28f4edeadfbbd73bc1f08538ee6441a34",
    "aec-engineering-design-process/SKILL.md": "63677b60897e2e7995ecb10addba7af824f4a5738d28bbf66c819000fc1fddad",
    "aec-engineering-design-process/references/process.md": "01f077f535a81cded103d5f60b3e2738e5bfce05d8df2cc01b0e10d0517ba681",
}.items():
    previous.setdefault(rel, set()).add(previous_sha)
for rel, hashes in {
    "aec-engineering-design-process/references/process.md": {
        "e97ffb5629c4df7033552c3608a5d202a16959a65bb2ec07b0834c8593c657d1",
        "9f74bed27690bd61c77693820f4e102c088005f483e19c83fe78feb6f0e856ef",
    },
    "kulman/references/sheet-review.md": {
        "9f432262c4a3e9388e25ca52a5ca045ac9598a73829af211692c4596221136f7",
        "c6dafbc4d284315c5aeb03ac98328f311490e9fc47bcdc0d542ef6f044efd71b",
    },
    "kulman/SKILL.md": {
        "547c5b0d4df42a220c93bd32329ae0b552971a69555f2d6f50f6ef1c91309b04",
        "7d1e10b8252d8dbc19107f1c09367bc0edb87a808ca9b3201c4979faf483ab9f",
    },
    "aec-engineering-design-process/SKILL.md": {
        "4144970e8727e4b1040bfe79a58f1f6b9383b91ae35f75934850517121b5f484",
        "cfb8cb05fe16eecb11ec873d6a44a93f504ee6db043827bee697b6bacf128846",
    },
    "aec-design-security-systems/SKILL.md": {
        "dfefa0259e2842e55c63bdb0557853a2b607b77387f309303ace8a5abb733c57",
        "13f2cda18551340b4216a3196a1e0a778bd2509eafcd583b0510e548c67014d1",
    },
}.items():
    previous.setdefault(rel, set()).update(hashes)
previous["kulman/references/volume-review.md"] = {
    "2fee7dc4508d42b3a6fa0402252506d1def4e7d24b4a56aeba929bf717267a78",
    "fb099a4b8e6c8090d1bd98ac4a038d097fe49f7677bcdb5e9ddbd307ac9c74f8",
}
# Unmodified skills shipped with the previous kit.
for rel, previous_sha in {
    "kulman/SKILL.md": "aa0f24f71e7d9692ab1f065006858bec0f5e8e3103810d6ad1e28e7b97441a37",
    "kulman/references/design-tools.md": "94adc88867c3200c94c982b7bbd7a6c56d698fa5818b64985e194cfb54087446",
    "kulman/references/sheet-review.md": "eb71786f7737bdf899e4af537dcafb3381dd6b168329841e5e48772052994fa0",
    "kulman/references/volume-review.md": "a7fa965863c76510b829d5047bc5eccf25c7e02fa9cc811156551ded4acad1bc",
    "aec-design-security-systems/SKILL.md": "33fb72d21aa795f6530201cf19132a24e47e3e8f34639c338d3fd529a3fbe20a",
    "aec-design-security-systems/agents/openai.yaml": "820be4e875b0b4f97e3145bb7b490196f88013a74a92a3343338b78361f2de77",
    "aec-engineering-design-process/SKILL.md": "ed3624ec591ef2d7df391a5bcbfa85af526b53548d9bdfc624abcc7f7d8eaec7",
    "aec-engineering-design-process/references/process.md": "f78e951bfe68ad601204f494ab62b3370b8abcce9892dfb59bb5b32960392a4c",
}.items():
    previous.setdefault(rel, set()).add(previous_sha)
# Previous editable installation (0.7.0)
for rel, previous_sha in {
    "kulman/references/design-tools.md": "8b931c3a549792d0a2da9dfb340574f0b9bc603ec8328d68346095cf437d11c6",
    "kulman/SKILL.md": "773b46b84e03e1ab8791693577cd49601e850f91d6ce3675213c00f528e3215c",
    "aec-design-security-systems/SKILL.md": "fb92533bc3f2fe9677962053ec2121fb380f1d1e9cf2630f0b4aaf51f3851129",
    "aec-engineering-design-process/references/process.md": "0238922dbb929daf10f224d3b3be33f039d7d18a6598c6b87d2454e47aa2f28b",
    "aec-engineering-design-process/SKILL.md": "ee46188b012a68690d09324aebfdaf0bd712d6a7d6c562ac2738ff3813bc3fab",
}.items():
    previous.setdefault(rel, set()).add(previous_sha)
# Stock skills before the 0.9.0 rename.
for rel, previous_sha in {
    "kulman/SKILL.md": "88d45136df2027864e6b526dfee79640c76ce23d302a98efc8356eb9868ccf90",
    "aec-design-security-systems/SKILL.md": "bc16e5c00a3524781bede9967693709c6f160ae5c8fe1ec7809a567146921b00",
    "aec-engineering-design-process/SKILL.md": "8c9b598e437af66eb270e49e95e90b4501b83625d2d33097564cdaab92591786",
}.items():
    previous.setdefault(rel, set()).add(previous_sha)
pending = {}
for rel in (
    "aec-engineering-design-process/SKILL.md",
    "aec-engineering-design-process/agents/openai.yaml",
    "aec-engineering-design-process/references/process.md",
    "kulman/SKILL.md",
    "kulman/references/design-tools.md",
    "kulman/references/sheet-review.md",
    "kulman/references/volume-review.md",
    "aec-design-security-systems/SKILL.md",
    "aec-design-security-systems/agents/openai.yaml",
    "aec-reconcile-as-built/SKILL.md",
    "aec-issue-design-changes/SKILL.md",
    "aec-audit-dwg-quantities/SKILL.md",
    "hvac-check-network-consistency/SKILL.md",
    "hvac-design-vrf/SKILL.md",
    "hvac-check-installability/SKILL.md",
    "hvac-check-acoustics/SKILL.md",
    "hvac-validate-cfd/SKILL.md",
    "hvac-issue-rf-documentation/SKILL.md",
):
    skill = REPO / "skills" / rel
    dst = root / "skills" / rel
    new = skill.read_bytes()
    old_data = dst.read_bytes() if dst.exists() else None
    if old_data == new:
        continue
    # Editors may change only the UTF-8 BOM or Windows line endings.
    if old_data is not None:
        canonical = old_data.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")
        if canonical == new:
            continue
        digests = {hashlib.sha256(data).hexdigest() for data in (old_data, canonical)}
    if old_data is not None and digests.isdisjoint(previous.get(rel, set())):
        # This skill also exists as a standalone installation with its own references.
        if rel == "hvac-issue-rf-documentation/SKILL.md":
            print(f"Сохранён локальный навык {dst}. Сравните с {skill}")
            continue
        raise RuntimeError(f"Локальные изменения в {dst}. Сравните с {skill}")
    pending[dst] = (old_data, new)
before = cfg.read_bytes() if cfg.exists() else b""
current = tomllib.loads(before.decode("utf-8-sig"))
if "aec-design-kit" in current.get("mcp_servers", {}):
    raise RuntimeError(
        "Найдено старое подключение. Перенесите настройки по разделу обновления в README."
    )
old = current.get("mcp_servers", {}).get(key)
if old is None:
    addition = (
        "\n[mcp_servers."
        + key
        + "]\n"
        + "".join(k + " = " + json.dumps(v, ensure_ascii=False) + "\n" for k, v in entry.items())
    )
    updated = before + addition.encode("utf8")
    expected = tomllib.loads(before.decode("utf-8-sig"))
    expected.setdefault("mcp_servers", {})[key] = entry
    assert tomllib.loads(updated.decode("utf-8-sig")) == expected
    if cfg.exists() and cfg.read_bytes() != before:
        raise RuntimeError("Конфигурация изменилась во время настройки")
    with cfg.open("ab") as stream:
        stream.write(addition.encode("utf8"))
    if tomllib.loads(cfg.read_text("utf-8-sig")) != expected:
        raise RuntimeError("Проверить настройки Codex")
elif old.get("command") != exe or old.get("args") != entry["args"]:
    raise RuntimeError("Уже задан другой сервер под этим именем")
for dst, (old_data, new) in pending.items():
    dst.parent.mkdir(parents=True, exist_ok=True)
    if (dst.read_bytes() if dst.exists() else None) != old_data:
        raise RuntimeError(f"Файл изменился во время установки {dst}")
    dst.write_bytes(new)
    print("Installed", dst)
print(key, exe)
