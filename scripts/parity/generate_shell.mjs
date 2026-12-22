// Generate scoped shared-shell rules from immutable HTML v866 CSS.
// No new palettes, dimensions or design variants are invented here.
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../../frontend/',import.meta.url));
const require=createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || path.join(root,'package.json'));
const postcss=require('postcss');
const scope='.efhc-independent-shell[data-interface-app-mode="user"][data-efhc-source-styles="true"]';
const source=postcss.parse(fs.readFileSync(path.join(root,'public/FRONTEND_v866.css'),'utf8'));
function filter(container){
 const result=container.clone({nodes:[]});
 for(const node of container.nodes||[]){
  if(node.type==='rule'){
   const selectors=postcss.list.comma(node.selector).filter(s=>/\.efhc-(?:game-header|header-action|header-divider|game-nav)(?:[_\s.:[>]|$)/.test(s));
   if(selectors.length)result.append(node.clone({selector:selectors.map(s=>`${scope} :is(${s})`).join(',\n')}));
   // Shell-owned token definitions must override the superseded React palette
   // too. Copy only custom properties, leaving runtime viewport geometry alone.
   const roots=postcss.list.comma(node.selector).filter(s=>/\.efhc-independent-shell[^ >+~]*$/.test(s));
   const tokens=(node.nodes||[]).filter(n=>n.type==='decl'&&n.prop.startsWith('--'));
   if(roots.length&&tokens.length)result.append(node.clone({selector:roots.map(s=>`${scope}:is(${s})`).join(',\n'),nodes:tokens.map(n=>n.clone())}));
  }else if(node.type==='atrule'&&['media','supports','container'].includes(node.name)){
   const kept=filter(node);if(kept.nodes.length)result.append(kept);
  }
 }
 return result;
}
/* Share only Header targets with Admin; navigation and arbitrary content remain USER-only. */
function shareAdminHeader(css,userScope){
 const adminScope='.efhc-independent-shell[data-interface-app-mode="admin"][data-admin-header-projection="true"]';
 const guard=':where(.efhc-header-divider[data-shared-admin-header="true"],.efhc-header-divider[data-shared-admin-header="true"] *)';
 const header=/\.efhc-(?:game-header|header-action|header-divider)(?:[_\s.:\[>),]|$)/;
 function split(value){
  const result=[];let start=0,depth=0,quote='',escaped=false;
  for(let i=0;i<value.length;i++){
   const c=value[i];
   if(escaped){escaped=false;continue;}
   if(c==='\\'){escaped=true;continue;}
   if(quote){if(c===quote)quote='';continue;}
   if(c==='"'||c==="'"){quote=c;continue;}
   if(c==='('||c==='[')depth++;
   if(c===')'||c===']')depth--;
   if(c===','&&depth===0){result.push(value.slice(start,i).trim());start=i+1;}
  }
  result.push(value.slice(start).trim());return result;
 }
 function aliases(selector){
  return split(selector).filter(s=>s.startsWith(userScope+' :is(')&&header.test(s)).map(s=>{
   const tail=s.slice(userScope.length+1)
    .replaceAll('[data-interface-app-mode="user"]','[data-interface-app-mode="admin"]')
    .replaceAll('[data-global-theme-id','[data-admin-header-global-theme-id')
    .replaceAll('[data-color-theme-id','[data-admin-header-color-theme-id')
    .replaceAll('[data-theme-chroma-canon','[data-admin-header-chroma-canon')
    .replaceAll('[data-efhc-source-styles','[data-admin-header-projection');
   return adminScope+' '+guard+tail;
  });
 }
 let start=0,depth=0,quote='',comment=false,escaped=false;const insertions=[];
 for(let i=0;i<css.length;i++){
  const c=css[i],next=css[i+1];
  if(comment){if(c==='*'&&next==='/'){comment=false;i++;}continue;}
  if(escaped){escaped=false;continue;}
  if(c==='\\'){escaped=true;continue;}
  if(quote){if(c===quote)quote='';continue;}
  if(c==='"'||c==="'"){quote=c;continue;}
  if(c==='/'&&next==='*'){comment=true;i++;continue;}
  if(c==='('||c==='[')depth++;
  if(c===')'||c===']')depth--;
  if(depth!==0)continue;
  if(c==='{'){
   const raw=css.slice(start,i),index=raw.indexOf(userScope+' :is(');
   if(index>=0&&!raw.slice(0,index).trim()){
    const selector=raw.slice(index).trimEnd(),add=aliases(selector);
    if(add.length)insertions.push([start+index+selector.length,',\n'+add.join(',\n')]);
   }
   start=i+1;
  }else if(c==='}'||c===';')start=i+1;
 }
 for(const [index,value] of insertions.reverse())css=css.slice(0,index)+value+css.slice(index);
 return css;
}
const projected=filter(source).toString().replace(/[ \t]+$/gm, '').trimEnd();
const adapter=`/* Generated from frozen FRONTEND_v866.css by scripts/parity/generate_shell.mjs.
   Scope: USER Header/navigation and bounded shared Admin Header. Shop does not match. */\n${shareAdminHeader(projected,scope)}\n`;
const destination=path.join(root,'public/user-shell.css');
if(process.argv.includes('--check')){
 if(fs.readFileSync(destination,'utf8')!==adapter)throw Error('v866 shared-shell adapter drift');
 console.log('V866_REACT_SHELL_DERIVATION=PASS');
}else fs.writeFileSync(destination,adapter);
await import('./generate_referrals.mjs');
