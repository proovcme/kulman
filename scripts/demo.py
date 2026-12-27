"""Load the two portable teaching records. No client data involved."""

import json

from kulman import storage
from kulman.model import Assembly
from kulman.server import kit_check, kit_import_project, kit_save_assembly

examples = storage.REPO / "examples"
data = json.loads((examples / "outlet.json").read_text("utf8"))
kit_save_assembly("outlet-demo", Assembly.model_validate(data))
kit_import_project("office-demo", str(examples / "office.json"))
print(json.dumps(kit_check("office-demo"), ensure_ascii=False, indent=2))
