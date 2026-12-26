function e(e){return[`=`,`+`,`-`,`@`,`	`,`\r`].includes(e.slice(0,1))&&!/^[-+]?\d[\d.,]*(?:[eE][-+]?\d+)?$/.test(e)?`'`+e:e}function t(e){return e==null?``:e instanceof Uint8Array?[...e].map(e=>e.toString(16).padStart(2,`0`)).join(``):String(e)}var n=(e,t)=>/["\r\n]/.test(e)||e.includes(t)?`"${e.replace(/"/g,`""`)}"`:e;function r(r,i,a=`,`){let o=[r.map(t=>n(e(String(t)),a)).join(a)];for(let r of i)o.push(r.map(r=>n(e(t(r)),a)).join(a));return o.join(`\r
`)+`\r
`}var i=t=>e(t.replace(/[\t\r\n]/g,` `));function a(e,n){let r=[e.map(e=>i(String(e))).join(`	`)];for(let e of n)r.push(e.map(e=>i(t(e))).join(`	`));return r.join(`
`)+`
`}export{r as n,a as r,t};