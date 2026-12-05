"""Offline, class-independent candidate coverage; not an Android target lock.

Model assets are supplied by the caller. Reference boxes are only used after
candidate generation, never as prompt points. No recording is uploaded.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import cv2
import numpy as np
import onnxruntime as ort


def box_iou(a, b):
    if a is None or b is None:
        return 0.0
    a, b = np.asarray(a), np.asarray(b)
    inter = np.maximum(np.minimum(a[2:], b[2:]) - np.maximum(a[:2], b[:2]), 0).prod()
    return float(inter / max(1e-10, np.prod(a[2:]-a[:2])+np.prod(b[2:]-b[:2])-inter))


def make_session(path):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


def fixed_grid(size):
    if size < 1:
        raise ValueError("grid size must be positive")
    axis = (np.arange(size) + .5) / size
    return [(float(x), float(y)) for y in axis for x in axis]


def candidate_from_mask(mask, score, *, min_score=.72):
    mask = np.asarray(mask) > 0
    if not np.isfinite(score) or score < min_score or not .0005 <= mask.mean() <= .65:
        return None
    h, w = mask.shape
    y, x = np.nonzero(mask)
    return {"box": [float(x.min()/w), float(y.min()/h), float((x.max()+1)/w),
                    float((y.max()+1)/h)], "score": float(score)}


class MobileSamCandidates:
    def __init__(self, encoder, decoder):
        self.encoder = make_session(encoder)
        self.decoder = make_session(decoder)

    def proposals(self, image, grid_size=8):
        h, w = image.shape[:2]
        scale = 1024/max(h,w)
        rh, rw = round(h*scale), round(w*scale)
        rgb = cv2.cvtColor(cv2.resize(image, (rw,rh)), cv2.COLOR_BGR2RGB).astype(np.float32)
        emb = self.encoder.run(None, {"input_image": np.ascontiguousarray(rgb)})[0]
        # Same aspect ratio for mask output, with a bounded standalone replay cost.
        out_scale = 336/max(h,w)
        oh, ow = round(h*out_scale), round(w*out_scale)
        proposals = []
        for x,y in fixed_grid(grid_size):
            masks, scores, _ = self.decoder.run(None, {
                "image_embeddings": emb,
                "point_coords": np.array([[[x*rw,y*rh],[0,0]]],np.float32),
                "point_labels": np.array([[1,-1]],np.float32),
                "mask_input": np.zeros((1,1,256,256),np.float32),
                "has_mask_input": np.zeros(1,np.float32),
                "orig_im_size": np.array([oh,ow],np.float32),
            })
            for mask, score in zip(masks[0], scores[0]):
                candidate = candidate_from_mask(mask, score)
                if candidate and not any(box_iou(candidate["box"], p["box"])>.90 for p in proposals):
                    proposals.append(candidate)
        return proposals


class YoloCandidates:
    """Nearest-neighbor letterbox and NMS matching the checked-in Kotlin detector.

    This is a box-only host port, not a claim of full production parity.
    """
    def __init__(self, model):
        self.model = make_session(model)

    def proposals(self,image,threshold=.25):
        h,w=image.shape[:2]
        scale=min(640/w,640/h)
        sw,sh=int(w*scale),int(h*scale)
        px,py=(640-sw)//2,(640-sh)//2
        canvas=np.full((640,640,3),114,np.uint8)
        canvas[py:py+sh,px:px+sw]=cv2.resize(image,(sw,sh),interpolation=cv2.INTER_NEAREST)
        rgb=np.ascontiguousarray(canvas[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)/255
        out=self.model.run(None,{self.model.get_inputs()[0].name:rgb})[0][0]
        classes=out.shape[0]-36
        scores=out[4:4+classes].max(axis=0)
        labels=out[4:4+classes].argmax(axis=0)
        boxes=[]
        for i in np.argsort(scores)[::-1]:
            if scores[i]<threshold:
                break
            cx,cy,bw,bh=out[:4,i]
            b=np.clip([(cx-bw/2-px)/scale/w,(cy-bh/2-py)/scale/h,
                       (cx+bw/2-px)/scale/w,(cy+bh/2-py)/scale/h],0,1).tolist()
            if any(box_iou(b,p["box"])>(.45 if p["class"]==labels[i] else .60) for p in boxes):
                continue
            boxes.append({"box":b,"score":float(scores[i]),"class":int(labels[i])})
        return boxes


def replay(args):
    refs=json.loads(args.cases.read_text())["cases"]
    cap=cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        raise RuntimeError("Unable to open recording")
    sam=MobileSamCandidates(args.encoder,args.decoder)
    yolo=YoloCandidates(args.yolo)
    rows=[]
    try:
        for ref in refs:
            if ref["status"]!="LIKELY":
                continue
            cap.set(cv2.CAP_PROP_POS_MSEC,float(ref["timestamp_s"])*1000)
            ok,frame=cap.read()
            if not ok:
                raise RuntimeError(f"Cannot decode case {ref['case_id']}")
            if args.crop:
                x0,y0,x1,y1=args.crop
                if not (0<=x0<x1<=frame.shape[1] and 0<=y0<y1<=frame.shape[0]):
                    raise ValueError("Crop outside frame")
                frame=frame[y0:y1,x0:x1]
            old=yolo.proposals(frame)
            new=sam.proposals(frame,args.grid)
            # Only evaluation sees the manually estimated target box.
            target=ref["reference_box"]
            row={"case":ref["case_id"],"yolo_count":len(old),"sam_count":len(new),
                 "yolo_best_iou":max((box_iou(p["box"],target) for p in old),default=0),
                 "sam_best_iou":max((box_iou(p["box"],target) for p in new),default=0)}
            rows.append(row)
            print(json.dumps(row),flush=True)
            args.output.write_text(json.dumps(rows,indent=2))
    finally:
        cap.release()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for flag in ("video","cases","encoder","decoder","yolo","output"):
        p.add_argument("--"+flag,type=Path,required=True)
    p.add_argument("--crop",type=int,nargs=4,metavar=("X0","Y0","X1","Y1"))
    p.add_argument("--grid",type=int,default=8)
    replay(p.parse_args())


if __name__=="__main__":
    main()
