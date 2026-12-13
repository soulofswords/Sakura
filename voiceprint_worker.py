"""Isolated optional CPU speaker encoder. No microphone or account access."""
import argparse,json
from pathlib import Path


def trim_voice(signal,rate):
    """Discard recorder lead-in/tail silence before comparing speaker embeddings."""
    import numpy as np
    frame=max(1,int(rate*.02));levels=np.array([np.sqrt(np.mean(signal[i:i+frame]**2)) for i in range(0,len(signal),frame)])
    if not len(levels):return signal
    active=np.flatnonzero(levels>max(.002,min(float(levels.max())*.15,.01)))
    if not len(active):return signal
    padding=int(rate*.12)
    return signal[max(0,int(active[0])*frame-padding):min(len(signal),(int(active[-1])+1)*frame+padding)]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--audio');args=parser.parse_args()
    from speechbrain.inference.classifiers import EncoderClassifier
    from speechbrain.utils.fetching import LocalStrategy
    folder=Path(args.model)
    if not args.audio:
        from huggingface_hub import snapshot_download
        from tqdm.auto import tqdm
        import threading,uuid,time
        output_lock=threading.Lock()
        class DownloadProgress(tqdm):
            def __init__(self,*a,**kw):
                self.download_id=uuid.uuid4().hex;self.last_report=0
                kw.pop('name',None);kw['disable']=False
                super().__init__(*a,**kw)
                self.report(True)
            def display(self,*a,**kw):pass
            def report(self,force=False):
                if getattr(self,'unit',None)=='B' and (force or time.monotonic()-self.last_report>=.2):
                    self.last_report=time.monotonic()
                    with output_lock:
                        print('SAKURA_DOWNLOAD:'+json.dumps({'id':self.download_id,'current':int(self.n),'total':int(self.total or 0)}),flush=True)
            def update(self,n=1):
                value=super().update(n);self.report();return value
            def close(self):
                self.report(True);return super().close()
        # This pinned Hub version uses its own byte bar inside http_get;
        # snapshot_download's tqdm_class alone only counts completed files.
        import huggingface_hub.file_download as file_download
        file_download.tqdm=DownloadProgress
        snapshot_download('speechbrain/spkrec-ecapa-voxceleb',revision='0f99f2d0ebe89ac095bcc5903c4dd8f72b367286',local_dir=folder,
                          allow_patterns=['hyperparams.yaml','embedding_model.ckpt','mean_var_norm_emb.ckpt','classifier.ckpt','label_encoder.txt'],tqdm_class=DownloadProgress)
    if not args.audio:print('SAKURA_PHASE:Loading voice model',flush=True)
    encoder=EncoderClassifier.from_hparams(source=str(folder),overrides={'pretrained_path':str(folder)},
        savedir=str(folder),
        run_opts={'device':'cpu'},local_strategy=LocalStrategy.COPY)
    if args.audio:
        import soundfile as sf
        import torch
        signal,rate=sf.read(args.audio,dtype='float32',always_2d=False)
        if signal.ndim>1:signal=signal.mean(axis=1)
        signal=trim_voice(signal,rate)
        if not .35<=len(signal)/rate<=30:raise ValueError('Use a clear recording between 0.35 and 30 seconds.')
        if rate!=16000:
            from scipy.signal import resample_poly
            from math import gcd
            divisor=gcd(rate,16000);signal=resample_poly(signal,16000//divisor,rate//divisor)
        if float((signal**2).mean())<.000004:raise ValueError('Recording is too quiet.')
        vector=encoder.encode_batch(torch.from_numpy(signal).unsqueeze(0)).detach().cpu().reshape(-1).tolist()
        print('SAKURA_VECTOR:'+json.dumps(vector),flush=True)
    else:print('SAKURA_READY',flush=True)


if __name__=='__main__':main()
