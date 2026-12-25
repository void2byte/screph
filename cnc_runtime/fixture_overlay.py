"""Rendering only: exact collision masks with screen-scaled contrasting borders."""
import cv2
import numpy as np


def draw(frame,physical,forbidden,width=2):
    if physical is None or forbidden is None:return
    selected=forbidden>0
    tint=frame.copy();tint[selected]=(40,35,245)
    frame[:]=cv2.addWeighted(frame,.62,tint,.38,0)
    yy,xx=np.indices(selected.shape)
    hatch=selected & ((xx+yy)%18<2)
    frame[hatch]=(140,130,255)
    for mask,color in ((forbidden,(40,40,255)),(physical,(255,255,255))):
        contours,_=cv2.findContours((mask>0).astype(np.uint8),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(frame,contours,-1,(10,10,10),width+3,cv2.LINE_AA)
        cv2.drawContours(frame,contours,-1,color,width,cv2.LINE_AA)
