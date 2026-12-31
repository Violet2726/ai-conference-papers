"""Use the pinned document detector with an explicit CPU budget in each worker."""

import ast
import threading
from pathlib import Path

import onnxruntime as ort
from babeldoc.docvision.doclayout import OnnxModel

from scisvc.sandbox import LAYOUT_FILE


class CpuLayoutModel(OnnxModel):
    """Retain BabelDOC's preprocessing, geometry and NMS with a bounded ONNX session."""

    def __init__(self):
        # The sandbox has already checked and mounted this exact file.
        # Opening the path lets ORT read the model directly and avoids
        # decoding it to a Python protobuf and serializing it a second time.
        self.model_path = str(Path.home() / ".cache/babeldoc" / LAYOUT_FILE)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.model = ort.InferenceSession(
            self.model_path, options, providers=["CPUExecutionProvider"]
        )
        fields = self.model.get_modelmeta().custom_metadata_map
        self._stride = ast.literal_eval(fields["stride"])
        self._names = ast.literal_eval(fields["names"])
        self.lock = threading.Lock()
