"""Estimated camera-space depth diagnostic: never labels a result calibrated or locked.

Separate from Android production. The reference box is used after inference only.
"""
import argparse
import json
import pathlib
import cv2
import numpy as np
import mediapipe as mp
from scipy.optimize import least_squares
from class_agnostic_replay import make_session, box_iou

def depth_geometry(im,session, height=896, tokens=2500):
 h,w=im.shape[:2]; hh=height;ww=round(w/h*hh)
 rgb=cv2.resize(im,(ww,hh))[:,:,::-1]
 p,_,m,scale=session.run(None,{'image':np.ascontiguousarray(rgb.transpose(2,0,1)[None],dtype=np.float32)/255,'num_tokens':np.array(tokens,dtype=np.int64)})
 p=p[0]; m=m[0]>.5; sc=float(scale.ravel()[0])
 hh,ww=p.shape[:2]; diag=np.hypot(hh,ww)
 u,v=np.meshgrid((np.arange(ww)+.5-ww/2)*2/diag,(np.arange(hh)+.5-hh/2)*2/diag)
 uv=np.stack((u,v),-1); sample=m & np.isfinite(p).all(-1)
 step=max(1,hh//224)
 sample[~(np.arange(hh)%step==0),:]=False; sample[:,~(np.arange(ww)%step==0)]=False
 xy=p[sample,:2]; z=p[sample,2]; tgt=uv[sample]
 a=np.stack((xy,-tgt),-1).reshape(-1,2); b=(tgt*z[:,None]).ravel()
 f,shift=np.linalg.lstsq(a,b,rcond=None)[0]
 lo=-float(np.min(z))+.0001
 def residual(q):
  f,s=q; return (f*xy/(z+s)[:,None]-tgt).ravel()
 q=least_squares(residual,[max(f,.05),max(shift,lo+.01)],bounds=([.01,lo],[10,max(lo+100,100)]),loss='soft_l1',f_scale=.02,max_nfev=30).x
 f,shift=q; d=(p[:,:,2]+shift)*sc; d[~m | (d<=0)]=np.nan
 fx=f*diag/2
 X=u*diag/2*d/fx;Y=v*diag/2*d/fx
 return np.stack((X,Y,d),-1),f* np.hypot(w,h)/2
def surface_hit(pm,ray,lm):
 o,d=ray; H,W=pm.shape[:2]; delta=pm-o; along=delta@d; residual=np.linalg.norm(delta-along[...,None]*d,axis=-1)
 # Remove visible hand hull, not the intended target.
 mask=np.zeros((H,W),np.uint8); pts=np.round(np.array(lm)[:,:2]*[W-1,H-1]).astype(np.int32)
 cv2.fillConvexPoly(mask,cv2.convexHull(pts),1); mask=cv2.dilate(mask,np.ones((9,9),np.uint8))
 good=np.isfinite(residual)&(along>.06)&(along<6)&(mask==0)&(residual<.025+.035*along)
 if not good.any():return None
 coords=np.argwhere(good); dist=along[good]; perp=residual[good]; best=np.argmin(dist+.5*perp)
 y,x=coords[best]; return (float((x+.5)/W),float((y+.5)/H),float(dist[best]),float(perp[best]))
def segment(im,hit,lm,enc,dec,pm,ray):
 H,W=im.shape[:2]; scale=1024/max(H,W); rh,rw=round(H*scale),round(W*scale)
 rgb=cv2.resize(im,(rw,rh))[:,:,::-1].astype(np.float32)
 emb=enc.run(None,{'input_image':np.ascontiguousarray(rgb)})[0]
 tip=np.array(lm)[8,:2]; palm=np.array(lm)[0,:2]
 pts=np.array([[hit[0]*rw,hit[1]*rh],[tip[0]*rw,tip[1]*rh],[palm[0]*rw,palm[1]*rh]],np.float32)
 masks,scores,_=dec.run(None,{'image_embeddings':emb,'point_coords':pts[None],'point_labels':np.array([[1,0,0]],np.float32),'mask_input':np.zeros((1,1,256,256),np.float32),'has_mask_input':np.zeros(1,np.float32),'orig_im_size':np.array([H,W],np.float32)})
 # Require support from actual nearby 3D points, not exact mask membership
 # of a single quantized hit pixel. The ray itself is never modified.
 o,d=ray; delta=pm-o; along=delta@d; residual=np.linalg.norm(delta-along[...,None]*d,axis=-1)
 ph,pw=pm.shape[:2]
 hand=np.zeros((ph,pw),np.uint8)
 pts=np.rint(np.asarray(lm)[:,:2]*[pw-1,ph-1]).astype(np.int32)
 cv2.fillConvexPoly(hand,cv2.convexHull(pts),1)
 hand=cv2.dilate(hand,np.ones((9,9),np.uint8))
 support=np.isfinite(residual)&(along>max(.06,hit[2]-.04))&(along<hit[2]+.12)&(residual<.025+.035*along)&(hand==0)
 choices=[]
 for mask,score in zip(masks[0],scores[0]):
  m=mask>0; hh,ww=m.shape; y,x=np.nonzero(m)
  if len(x)==0 or m.mean()>.65 or m.mean()<.0005 or score<.72:continue
  reduced=cv2.resize(m.astype(np.uint8),(pw,ph),interpolation=cv2.INTER_NEAREST)>0
  if np.count_nonzero(reduced&support)<3:continue
  # A candidate mask occupying the actual hand hull is not an object target.
  if np.count_nonzero(reduced&(hand>0))/max(1,np.count_nonzero(hand))>.25:continue
  choices.append((float(score),[float(x.min()/ww),float(y.min()/hh),float((x.max()+1)/ww),float((y.max()+1)/hh)],m))
 return max(choices,key=lambda x:x[0]) if choices else None
def measured_joint_ray(lm, pm, focal, wh):
    w,h=wh
    H,W=pm.shape[:2]
    lm=np.asarray(lm)
    uv=lm[:,:2]*[w,h]
    pts=[]
    for i in (5,6,7,8):
        x,y=np.rint(lm[i,:2]*[W-1,H-1]).astype(int)
        if not (0<=x<W and 0<=y<H):
            return None, {"reason":"joint_outside_frame"}
        patch=pm[max(0,y-2):y+3,max(0,x-2):x+3,2]
        if not np.isfinite(patch).any():
            return None, {"reason":"joint_depth_missing"}
        z=np.nanpercentile(patch,20)
        if not np.isfinite(z) or z<=0:
            return None, {"reason":"joint_depth_invalid"}
        pts.append([(uv[i,0]-w/2)*z/focal,(uv[i,1]-h/2)*z/focal,z])
    pts=np.array(pts)
    lengths=np.linalg.norm(np.diff(pts,axis=0),axis=1)
    info={"joint_lengths_estimated":lengths.tolist()}
    if not np.all((lengths>.005)&(lengths<.09)):
        return None,{**info,"reason":"inconsistent_joint_depth"}
    direction=pts[-1]-pts[0]
    mag=np.linalg.norm(direction)
    if mag<.005:
        return None,{**info,"reason":"degenerate_ray"}
    direction/=mag
    return (pts[-1],direction),{**info,"direction":direction.tolist()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for flag in ("video","cases","hand","depth","encoder","decoder","output"):
        p.add_argument("--"+flag,type=pathlib.Path,required=True)
    p.add_argument("--crop",type=int,nargs=4)
    p.add_argument("--height",type=int,default=896)
    p.add_argument("--tokens",type=int,default=2500)
    args=p.parse_args()
    refs=json.loads(args.cases.read_text())["cases"]
    depth,enc,dec=map(make_session,(args.depth,args.encoder,args.decoder))
    hand=mp.tasks.vision.HandLandmarker.create_from_options(mp.tasks.vision.HandLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(args.hand)),
        num_hands=2,min_hand_detection_confidence=.15,min_hand_presence_confidence=.15))
    cap=cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        raise RuntimeError("Cannot open video")
    rows=[]
    try:
        for ref in refs:
            cap.set(cv2.CAP_PROP_POS_MSEC,ref["timestamp_s"]*1000)
            ok,im=cap.read()
            if not ok:
                raise RuntimeError(f"Cannot decode {ref['case_id']}")
            if args.crop:
                x0,y0,x1,y1=args.crop
                im=im[y0:y1,x0:x1]
            h,w=im.shape[:2]
            result=hand.detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=cv2.cvtColor(im,cv2.COLOR_BGR2RGB)))
            row={"case":ref["case_id"],"reference_status":ref["status"],
                 "calibration":"MODEL_ESTIMATED_NOT_CALIBRATED","hands":[]}
            if result.hand_landmarks:
                pm,f=depth_geometry(im,depth,args.height,args.tokens)
                row["estimated_focal_px"]=float(f)
                for landmarks in result.hand_landmarks:
                    lm=np.array([[p.x,p.y,p.z] for p in landmarks])
                    ray,stats=measured_joint_ray(lm,pm,f,(w,h))
                    if ray is not None:
                        hit=surface_hit(pm,ray,lm)
                        stats["hit"]=hit
                        if hit:
                            mask=segment(im,hit,lm,enc,dec,pm,ray)
                            if mask:
                                score,box,_=mask
                                stats.update(mask_score=score,box=box,
                                             evaluated_iou=box_iou(box,ref["reference_box"]))
                    row["hands"].append(stats)
            rows.append(row)
            print(json.dumps(row),flush=True)
            args.output.write_text(json.dumps(rows,indent=2))
    finally:
        hand.close()
        cap.release()

if __name__=="__main__":
    main()
