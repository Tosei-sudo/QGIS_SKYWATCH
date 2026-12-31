"""
qgis_io/ai_runtime on a GPU (2026-11-29, tsudo: 「QGIS の OpenCL によるGPU利用を
有効化しているんだけど、ミカゲから活用できてる？」 → the Windows zip carries
ONNX Runtime's DirectML build): which adapter DirectML is asked for, the
session options it needs, the CPU when the GPU cannot load or run a model,
and one run at a time on a GPU. ONNX Runtime is a stand-in here: this
container has no GPU, and DirectML is Windows only.
"""
import threading
import time
import types

import numpy as np
import pytest

from mikage.qgis_io import ai_runtime

DML, CUDA, CPU = "DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"


class InvalidArgument(Exception):
    """As ONNX Runtime's (onnxruntime_pybind11_state.InvalidArgument): inputs the model does not take."""


class Value:
    def __init__(self, name):
        self.name, self.type, self.shape = name, "tensor(float)", [1, 4]


class FakeOrt(types.ModuleType):
    """ONNX Runtime with `available` providers; `load(provider, options)` decides if a session opens, `run(provider)` what it does."""

    class GraphOptimizationLevel:
        ORT_ENABLE_ALL = 99

    class ExecutionMode:
        ORT_SEQUENTIAL, ORT_PARALLEL = 0, 1

    class SessionOptions:
        def __init__(self):
            self.enable_mem_pattern = True
            self.execution_mode = 0
            self.intra_op_num_threads = 0
            self.graph_optimization_level = 0

    def __init__(self, available, load=lambda provider, options: True, run=None):
        super().__init__("onnxruntime")
        self.available, self.load, self.on_run = available, load, run
        self.sessions = []  # (provider, provider options, session options), in the order asked

    def get_available_providers(self):
        return list(self.available)

    def InferenceSession(self, path, sess_options=None, providers=()):  # noqa: N802 (ONNX Runtime's name)
        (entry,) = providers
        provider, options = entry if isinstance(entry, tuple) else (entry, None)
        self.sessions.append((provider, options, sess_options))
        if not self.load(provider, options):
            raise RuntimeError(f"{provider} を作れない\n詳細")
        return Session(self, provider)


class Session:
    def __init__(self, ort, provider):
        self.ort, self.provider, self.runs = ort, provider, 0

    def get_modelmeta(self):
        return types.SimpleNamespace(custom_metadata_map={"task": "detect"})

    def get_inputs(self):
        return [Value("images")]

    def get_outputs(self):
        return [Value("out")]

    def get_providers(self):
        return [self.provider, CPU] if self.provider != CPU else [CPU]

    def run(self, names, feeds):
        self.runs += 1
        if self.ort.on_run:
            self.ort.on_run(self.provider)
        return [np.full((1, 4), 1.0 if self.provider == CPU else 2.0, np.float32)]


@pytest.fixture
def said(monkeypatch):
    lines = []
    monkeypatch.setattr(ai_runtime, "_say", lines.append)
    return lines


def with_ort(monkeypatch, ort):
    monkeypatch.setattr(ai_runtime, "_ort", ort)
    return ort


FEED = {"images": np.zeros((1, 4), np.float32)}


def test_on_directml_the_fastest_gpu_is_asked_for_with_the_options_it_needs(monkeypatch, said):
    ort = with_ort(monkeypatch, FakeOrt([DML, CPU]))
    model = ai_runtime.create_model("m.onnx", "検出")
    assert (model.backend, model.provider, model.on_gpu) == ("GPU（DirectML）", DML, True)
    ((provider, options, session_options),) = ort.sessions
    assert provider == DML and options == {"performance_preference": "high_performance", "device_filter": "gpu"}
    # ONNX Runtime's DirectML notes: no memory pattern, no parallel execution.
    assert session_options.enable_mem_pattern is False
    assert session_options.execution_mode == FakeOrt.ExecutionMode.ORT_SEQUENTIAL
    assert model.run(FEED)["out"][0, 0] == 2.0
    assert said == []


def test_a_directml_without_the_adapter_choice_takes_its_first_adapter(monkeypatch, said):
    """ONNX Runtime before 1.20 does not know performance_preference / device_filter."""
    ort = with_ort(monkeypatch, FakeOrt([DML, CPU], load=lambda provider, options: not options))
    model = ai_runtime.create_model("m.onnx")
    assert model.backend == "GPU（DirectML）"
    assert [(p, o is not None) for p, o, _ in ort.sessions] == [(DML, True), (DML, False)]
    assert said == []


def test_without_a_gpu_the_model_runs_on_the_cpu_and_the_log_says_why(monkeypatch, said):
    """The DirectML build lists DirectML on every PC: one without a DirectX 12 GPU (a virtual machine…) cannot open it."""
    ort = with_ort(monkeypatch, FakeOrt([DML, CPU], load=lambda provider, options: provider == CPU))
    model = ai_runtime.create_model("m.onnx", "検出")
    assert (model.backend, model.on_gpu) == ("CPU", False)
    assert [p for p, _, _ in ort.sessions] == [DML, DML, CPU]
    # The CPU keeps ONNX Runtime's own defaults.
    assert ort.sessions[-1][2].enable_mem_pattern is True
    assert said == ["AI のモデル 検出 は CPU で実行（GPU（DirectML）で実行不可: DmlExecutionProvider を作れない）"]
    assert model.run(FEED)["out"][0, 0] == 1.0


def test_cuda_first_then_directml_then_the_cpu(monkeypatch, said):
    ort = with_ort(monkeypatch, FakeOrt([CUDA, DML, CPU], load=lambda provider, options: provider != CUDA))
    assert ai_runtime.create_model("m.onnx").backend == "GPU（DirectML）"
    assert [p for p, _, _ in ort.sessions] == [CUDA, DML]
    assert said == ["AI のモデル m.onnx は GPU（DirectML）で実行（GPU（CUDA）で実行不可: CUDAExecutionProvider を作れない）"]


def test_the_gpu_can_be_left_out(monkeypatch, said):
    ort = with_ort(monkeypatch, FakeOrt([DML, CPU]))
    assert ai_runtime.create_model("m.onnx", use_gpu=False).backend == "CPU"
    assert [p for p, _, _ in ort.sessions] == [CPU]


def test_no_provider_at_all_is_an_error_with_its_code(monkeypatch, said):
    with_ort(monkeypatch, FakeOrt([DML, CPU], load=lambda provider, options: False))
    with pytest.raises(ai_runtime.AiError, match="モデルは読み込み不可") as caught:
        ai_runtime.create_model("m.onnx")
    assert caught.value.code == "E604"


def test_a_run_the_gpu_fails_is_run_again_on_the_cpu_which_the_model_keeps_to(monkeypatch, said):
    """A driver reset (DXGI_ERROR_DEVICE_REMOVED), the GPU's memory full: the person still gets the result."""
    def run(provider):
        if provider == DML:
            raise RuntimeError("D3D12: device removed")

    ort = with_ort(monkeypatch, FakeOrt([DML, CPU], run=run))
    model = ai_runtime.create_model("m.onnx", "検出")
    gpu = model.session
    assert model.run(FEED)["out"][0, 0] == 1.0
    assert (model.backend, model.on_gpu) == ("CPU（GPU での動作に失敗）", False)
    assert said == ["AI のモデル 検出 は GPU（DirectML）で動作しなかったため CPU で実行（D3D12: device removed）"]
    model.run(FEED)
    assert gpu.runs == 1 and model.session.runs == 2
    assert [p for p, _, _ in ort.sessions] == [DML, CPU]


def test_a_model_the_gpu_failed_is_tried_on_the_gpu_again_later_and_its_file_before_let_go(monkeypatch, said, tmp_path):
    """The GPU's memory full for a while (文章の手伝い's model on it): back on the GPU later, not for the whole session."""
    full = [True]

    def run(provider):
        if provider == DML and full[0]:
            raise RuntimeError("DML: E_OUTOFMEMORY")

    with_ort(monkeypatch, FakeOrt([DML, CPU], run=run))
    monkeypatch.setattr(ai_runtime, "_loaded", {})
    path = tmp_path / "m.onnx"
    path.write_bytes(b"1")
    model = ai_runtime.model_from(str(path), "検出")
    model.run(FEED)
    assert not model.on_gpu and ai_runtime.model_from(str(path)) is model  # kept to the CPU meanwhile
    full[0] = False
    model.fell_at -= ai_runtime.GPU_RETRY_SECONDS
    again = ai_runtime.model_from(str(path), "検出")
    assert again is not model and again.on_gpu
    # Its file written again (AI 学習): the session of the file before let go, not kept beside it.
    path.write_bytes(b"22")
    newer = ai_runtime.model_from(str(path), "検出")
    assert newer is not again and list(ai_runtime._loaded.values()) == [newer]


def test_inputs_the_model_does_not_take_are_not_run_again_on_the_cpu(monkeypatch, said):
    def run(provider):
        raise InvalidArgument("Got invalid dimensions for input: images")

    with_ort(monkeypatch, FakeOrt([DML, CPU], run=run))
    model = ai_runtime.create_model("m.onnx")
    with pytest.raises(InvalidArgument):
        model.run(FEED)
    assert model.on_gpu and said == []


def test_runs_on_a_gpu_go_one_at_a_time(monkeypatch, said):
    """ONNX Runtime's DirectML takes no parallel Run calls on one session (detection and the click tool can share a model)."""
    state = {"now": 0, "most": 0}
    guard = threading.Lock()

    def run(provider):
        with guard:
            state["now"] += 1
            state["most"] = max(state["most"], state["now"])
        time.sleep(0.05)
        with guard:
            state["now"] -= 1

    with_ort(monkeypatch, FakeOrt([DML, CPU], run=run))
    model = ai_runtime.create_model("m.onnx")
    threads = [threading.Thread(target=model.run, args=(FEED,)) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["most"] == 1
