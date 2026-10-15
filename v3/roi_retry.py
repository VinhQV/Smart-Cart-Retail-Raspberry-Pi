"""One bounded same-image retry around moving texture, never around a hand label."""
import cv2
import numpy as np

from frame_quality import thumbnail,foreground_mask,corner_fragment


def moving_roi(image,reference):
    gray,base = thumbnail(image),thumbnail(reference)
    motion = foreground_mask(gray,base).astype(np.uint8)
    interior = cv2.erode(motion,np.ones((3,3),np.uint8))
    detail = np.abs(cv2.Laplacian(gray,cv2.CV_32F))
    seeds = ((detail >= 35) & (interior != 0)).astype(np.uint8)
    if np.count_nonzero(seeds) < 24:
        return None
    joined = cv2.morphologyEx(seeds,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
    count,labels,stats,_ = cv2.connectedComponentsWithStats(joined,8)
    candidates = []
    for index in range(1,count):
        x,y,w,h,area = stats[index]
        if w < 6 or h < 6 or area < 24:
            continue
        region = labels == index
        candidates.append((float(detail[region & (seeds != 0)].sum()),x,y,w,h))
    if not candidates:
        return None
    _,x,y,w,h = max(candidates)
    px,py = max(8,int(w*.2)),max(8,int(h*.2))
    left,top = max(0,x-px),max(0,y-py)
    right,bottom = min(160,x+w+px),min(120,y+h+py)
    fraction = (right-left)*(bottom-top)/(160*120)
    if not .05 <= fraction <= .75:
        return None
    height,width = image.shape[:2]
    bounds = (int(left*width/160),int(top*height/120),int(right*width/160),int(bottom*height/120))
    return bounds,motion,seeds


def visible_product(box,image,motion,seeds=None):
    if corner_fragment(box,image.shape):
        return False
    x,y,w,h = box
    height,width = image.shape[:2]
    left,right = np.clip([int(x*160/width),int((x+w)*160/width)+1],0,160)
    top,bottom = np.clip([int(y*120/height),int((y+h)*120/height)+1],0,120)
    region = motion[top:bottom,left:right]
    return bool(region.size and np.count_nonzero(region)>=3 and region.mean()>=.025
                and (seeds is None or np.count_nonzero(seeds[top:bottom,left:right])>=24))


def retry_rows(detector,image,reference,rows,names,confidence=.8,crop_confidence=.85):
    """Returns rows, attempted, ROI; all returned boxes use original image coordinates."""
    motion = foreground_mask(thumbnail(image),thumbnail(reference))
    if any(names[cid]!='tay' and score>=confidence and visible_product(box,image,motion)
           for box,cid,score in rows):
        return tuple(rows),False,None
    candidate = moving_roi(image,reference)
    if candidate is None:
        return tuple(rows),False,None
    bounds,motion,seeds = candidate
    left,top,right,bottom = bounds
    cropped = detector.detect(np.ascontiguousarray(image[top:bottom,left:right]))
    extra = []
    for (x,y,w,h),cid,score in cropped:
        box = (x+left,y+top,w,h)
        if names[cid]!='tay' and score>=max(confidence,crop_confidence) and visible_product(box,image,motion,seeds):
            extra.append((box,int(cid),float(score)))
    # The original frame must still expose multiple strong/conflicting objects.
    # Same-class overlapping crop/full predictions are one object, not two.
    merged = list(rows)
    for box,cid,score in extra:
        x,y,w,h = box
        keep = []
        for previous in merged:
            (a,b,c,d),other,_ = previous
            overlap = max(0,min(x+w,a+c)-max(x,a))*max(0,min(y+h,b+d)-max(y,b))
            union = w*h+c*d-overlap
            if cid==other and union>0 and overlap/union>=.3:
                continue
            keep.append(previous)
        merged = [*keep,(box,cid,score)]
    return tuple(merged),True,bounds
