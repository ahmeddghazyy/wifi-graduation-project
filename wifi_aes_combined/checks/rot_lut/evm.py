import sys, numpy as np
for v in sys.argv[1:]:
    e=np.loadtxt(v+"/equalizer_out.txt"); e=e[:,-2]+1j*e[:,-1]; fcs=open(v+"/fcs_out.txt").read().split()
    d=e[48*3:]; s=np.sqrt(np.mean(abs(d)**2)/10); g=np.array([-3,-1,1,3]); z=d/s
    q=g[abs(z.real[:,None]-g).argmin(1)]+1j*g[abs(z.imag[:,None]-g).argmin(1)]; a=np.vdot(q,z)/np.vdot(q,q); err=z/a-q
    m=len(err)//52; per=[10*np.log10(np.mean(abs(err[i*52:(i+1)*52])**2)/10) for i in range(0,m,max(m//8,1))]
    print(v,"fcs",fcs,"points",len(d),"EVM %.1f dB"%(10*np.log10(np.mean(abs(err)**2)/10)),"along the packet:",np.round(per,1))
