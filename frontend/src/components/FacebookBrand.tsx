import React, { useState } from 'react';

/** Facebook's recognizable f mark, rendered locally (no remote fonts or assets). */
export function FacebookMark({ className = 'h-5 w-5' }: { className?: string }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true" className={className} fill="currentColor"><path d="M24 12a12 12 0 1 0-13.875 11.854V15.47H7.078V12h3.047V9.356c0-3.007 1.791-4.669 4.532-4.669 1.313 0 2.687.234 2.687.234v2.953H15.83c-1.49 0-1.955.925-1.955 1.874V12h3.328l-.532 3.47h-2.796v8.384A12 12 0 0 0 24 12z"/></svg>;
}

export function FacebookPageAvatar({ name, image }: { name: string; image?: string }) {
  const [failedImage, setFailedImage] = useState<string | undefined>();
  const valid = !!image && /^data:image\/(jpeg|png|webp);base64,/.test(image) && failedImage !== image;
  return <div className="relative h-14 w-14 shrink-0">
    <div className="flex h-full w-full items-center justify-center overflow-hidden rounded-2xl border border-blue-100 bg-gradient-to-br from-blue-50 to-indigo-100 text-[#1877F2] shadow-sm">
      {valid ? <img src={image} alt={name + ' Page profile picture'} className="h-full w-full object-cover" onError={() => setFailedImage(image)} /> : <FacebookMark className="h-7 w-7" />}
    </div>
    {valid && <span className="absolute -bottom-1 -right-1 flex h-5 w-5 items-center justify-center rounded-full border-2 border-white bg-white text-[#1877F2] shadow-sm"><FacebookMark className="h-4 w-4" /></span>}
  </div>;
}
