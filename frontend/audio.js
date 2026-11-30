const wavRate=16000;

export function pcmWav(samples){
  const bytes=new DataView(new ArrayBuffer(44+2*samples.length));
  const tag=(offset,name)=>{
    for(let index=0;index<name.length;index++)bytes.setUint8(offset+index,name.charCodeAt(index));
  };
  tag(0,'RIFF');
  bytes.setUint32(4,36+2*samples.length,true);
  tag(8,'WAVE');
  tag(12,'fmt ');
  bytes.setUint32(16,16,true);
  bytes.setUint16(20,1,true);
  bytes.setUint16(22,1,true);
  bytes.setUint32(24,wavRate,true);
  bytes.setUint32(28,2*wavRate,true);
  bytes.setUint16(32,2,true);
  bytes.setUint16(34,16,true);
  tag(36,'data');
  bytes.setUint32(40,2*samples.length,true);
  for(let index=0;index<samples.length;index++){
    const sample=Math.min(1,Math.max(-1,samples[index]));
    bytes.setInt16(44+2*index,sample*(sample<0?32768:32767),true);
  }
  return new Blob([bytes],{type:'audio/wav'});
}

export async function recordingToPcm(blob){
  const Context=window.AudioContext||window.webkitAudioContext;
  const Offline=window.OfflineAudioContext||window.webkitOfflineAudioContext;
  const decoder=new Context();
  try{
    const audio=await decoder.decodeAudioData(await blob.arrayBuffer());
    const resampler=new Offline(1,Math.max(1,Math.round(audio.duration*wavRate)),wavRate);
    const source=resampler.createBufferSource();
    source.buffer=audio;
    source.connect(resampler.destination);
    source.start();
    const mono=await resampler.startRendering();
    return pcmWav(mono.getChannelData(0));
  }finally{
    await decoder.close();
  }
}

export function finishOnSilence(stream,finish,onVoice=()=>{}){
  const Context=window.AudioContext||window.webkitAudioContext;
  if(!Context)return;
  const context=new Context();
  const analyser=context.createAnalyser();
  const source=context.createMediaStreamSource(stream);
  source.connect(analyser);
  const samples=new Float32Array(analyser.fftSize);
  let lastVoice=0;
  let frame;
  function check(now){
    analyser.getFloatTimeDomainData(samples);
    const power=samples.reduce((sum,level)=>sum+level*level,0)/samples.length;
    if(power>0.0001){lastVoice=now;onVoice();}
    if(lastVoice&&now-lastVoice>1000){finish();return;}
    frame=requestAnimationFrame(check);
  }
  void context.resume().catch(()=>{});
  frame=requestAnimationFrame(check);
  return ()=>{
    cancelAnimationFrame(frame);
    source.disconnect();
    void context.close().catch(()=>{});
  };
}
