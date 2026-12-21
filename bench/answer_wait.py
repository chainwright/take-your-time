import sys,wave,array,math
for n in (0,1):
    w=wave.open(f"{sys.argv[1]}/{n}.wav");r=w.getframerate();a=array.array('h',w.readframes(w.getnframes()))
    for ch,nm in((0,"caller"),(1,"line  ")):
        s=a[ch::2];h=r//20;on=[]
        for i in range(0,len(s)-h,h):
            if math.sqrt(sum(x*x for x in s[i:i+h])/h)>150:
                t=i/r
                if on and t-on[-1][1]<0.45: on[-1][1]=t+.05
                else: on.append([t,t+.05])
        print(n,nm," ".join(f"{x:.1f}-{y:.1f}" for x,y in on if y-x>.15))
