"""Load isolated lab modules as the host package does, not as production duel modules."""
import importlib
from pathlib import Path
import sys
import types

PACKAGE = "mai_play_lab_experimental_tests"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules.setdefault(PACKAGE, package)
bridge = importlib.import_module(PACKAGE + ".train.experimental_brain_bridge")
memory = importlib.import_module(PACKAGE + ".train.experimental_decision_memory")
audit = importlib.import_module(PACKAGE + ".train.experimental_decision_audit")
