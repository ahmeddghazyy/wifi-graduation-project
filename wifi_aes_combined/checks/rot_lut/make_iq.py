import sys, numpy as np
x=np.loadtxt(sys.argv[1]); x=x[:,0]+1j*x[:,1]; n=len(x); cfo,fs,fc=20e3,20e6,2400e6
N=n+4096; X=np.fft.fft(np.r_[np.zeros(100),x,np.zeros(N-n-100)]); f=np.fft.fftfreq(N)
t=np.arange(N)*(1+cfo/fc); y=np.empty(N,complex)          # exact band-limited resampling at the shifted clock
for i in range(0,N,256): y[i:i+256]=(np.exp(2j*np.pi*np.outer(t[i:i+256],f))@X)/N
y=y[:n+700]*np.exp(2j*np.pi*cfo*np.arange(n+700)/fs)
p=np.mean(abs(x)**2); r=np.random.default_rng(1); snr=float(sys.argv[3]) if len(sys.argv)>3 else 25
y+=np.sqrt(p/10**(snr/10)/2)*(r.standard_normal(len(y))+1j*r.standard_normal(len(y)))
with open(sys.argv[2],"w") as g:
    g.write("0 0 0 0 0 0 0 2400 1\n"); np.savetxt(g,np.c_[y.real,y.imag].round().astype(int),fmt="%d")
