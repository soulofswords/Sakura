"""Optional per-user GPU Kokoro. Isolate CUDA ONNX Runtime from the CPU backend."""
import json
import os
from pathlib import Path
import struct
import sys


def serve(root):
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    packages = root / 'voice-cuda'
    sys.path.insert(0, str(packages))
    cuda = Path(os.environ['CUDA_PATH']) / 'bin'
    libs = Path((packages / 'cudnn-path.txt').read_text().strip())
    if not libs.is_absolute() or not cuda.is_absolute():
        raise ValueError('Absolute DLL paths required')
    import ctypes
    dirs = [os.add_dll_directory(str(path)) for path in (cuda, libs)]
    os.environ['PATH'] = os.pathsep.join([str(libs), str(cuda), os.environ['PATH']])
    dlls = [ctypes.WinDLL(str(libs / name)) for name in (
        'cudnn64_9.dll', 'cudnn_ops64_9.dll', 'cudnn_cnn64_9.dll', 'cudnn_adv64_9.dll')]
    import numpy as np
    import onnxruntime as ort
    from kokoro_onnx import Kokoro
    ort.set_default_logger_severity(3)
    opt = ort.SessionOptions()
    opt.log_severity_level = 3
    opt.intra_op_num_threads = 4
    opt.inter_op_num_threads = 1
    opt.enable_mem_pattern = False
    opt.add_session_config_entry('session.intra_op.allow_spinning', '0')
    provider = ('CUDAExecutionProvider', {'cudnn_conv_algo_search':'HEURISTIC',
                                         'arena_extend_strategy':'kSameAsRequested'})
    assets = root / 'kokoro-assets'
    session = ort.InferenceSession(str(assets / 'kokoro-float-local.onnx'),
                                   sess_options=opt, providers=[provider, 'CPUExecutionProvider'])
    if session.get_providers()[0] != provider[0]:
        raise RuntimeError('CUDA unavailable')
    engine = Kokoro.from_session(session, str(assets / 'voices-v1.0.bin'))
    for line in sys.stdin.buffer:
        samples, rate = engine.create(**json.loads(line))
        data = np.asarray(samples, dtype='<f4').tobytes()
        out.write(struct.pack('<II', len(data), rate))
        out.write(data)
        out.flush()


if __name__ == '__main__':
    serve(Path(sys.argv[1]))
