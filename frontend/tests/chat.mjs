import {preview} from 'vite'
import {createRequire} from 'node:module'
import assert from 'node:assert/strict'
const {chromium}=createRequire(import.meta.url)('playwright-core')
process.env.VITE_API_URL='http://127.0.0.1:5179'
const config={build:{outDir:process.env.EVE_DIST || 'dist',emptyOutDir:false},logLevel:'error',preview:{host:'127.0.0.1',port:5179,strictPort:true}}
const server=await preview(config)
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN})
const page=await browser.newPage()
page.setDefaultTimeout(12000)
page.on('pageerror',e=>console.log(e.message))
let finish,form,stops=0,polls=0,submissions=0
await page.route("**/*",async route=>{
 if(!route.request().url().startsWith(process.env.VITE_API_URL+'/'))return route.abort()
 const req=route.request(),path=new URL(req.url()).pathname
 const user={user_id:1, email:'dev@example.com',role:'user',is_admin:false,name:'Dev'}
 let json=user
 if(path.endsWith('/message')){
   submissions++
   form=req.postData()
   json=await new Promise(r=>finish=r)
 } else if(path.includes('/jobs/')){
   const id=path.split('/')[4]
   assert.ok(id && form.includes(id))
   if(path.endsWith('/cancel')){
    assert.equal(req.method(),'POST')
    stops++
    json={request_id:id,execution_status:'cancelled',response:'Task cancelled.',conversation_id:'demo'}
    finish(json)
   }else{
    polls++
    json={execution_status:'running',steps:[{id:'a',capability:'coding',status:polls===1?'queued':'running',worker:polls===1?null:'Coder-A'},{id:'b',capability:'analysis',status:'queued'}]}
   }
 }else if(path.includes('/history/')) json={messages:[{role:'assistant',content:'Task cancelled.',files:[{filename:'one.pdf'},{filename:'two.pdf'}]}]}
 else if(path.includes('conversations')) json={conversations:[]}
 else if(!/^\/(api|auth)\//.test(path))return route.continue()
 await route.fulfill({json})
})
try{
await page.goto(process.env.VITE_API_URL+'/dashboard')
const input=page.getByTestId("chat-input")
await input.fill('test progress')
await input.press('Enter')
await page.getByText('Coder-A').waitFor()
await page.reload()
await page.getByText('Coder-A').waitFor()
console.log('restored')
await page.setViewportSize({width:390,height:760})
assert.ok(await page.locator('.task-progress').evaluate(e=>e.scrollWidth<=e.clientWidth && e.getBoundingClientRect().right<=innerWidth))
await page.locator('.task-stop').click()
await page.getByText('Task cancelled.',{exact:true}).first().waitFor()
assert.equal(submissions,1)
assert.equal(stops,1)
assert.equal(await page.locator('.file-attachment-card').count(),2)
assert.ok(await input.isEnabled())
console.log('Chat smoke test passed',polls,stops)
}catch(e){console.log(page.url(),(await page.locator('body').innerText()).slice(0,400));throw e}
finally{await browser.close();server.httpServer.close()}
