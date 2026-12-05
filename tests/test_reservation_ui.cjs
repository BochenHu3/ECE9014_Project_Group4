// Targeted tests of the UI status policy and polling guard, using actual source.
// Run from patch root: node tests/test_reservation_ui.cjs
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const src=fs.readFileSync(path.join(__dirname,'../frontend/script.js'),'utf8');
const active=src.match(/const activeStates = [^\n]+;/)[0];
const policy=src.match(/const reservationActionable = [^\n]+;/)[0];
const poll=src.slice(src.indexOf('let reservationRefreshRunning=false;'),src.indexOf('setInterval(refreshReservationStatuses,15000);'));
assert(src.includes('setInterval(refreshReservationStatuses,15000);'));
assert(src.includes('if(reservationActionable(r)){a.push(button(\'Edit\''));
assert(src.includes('if(edit&&!reservationActionable(r))'));
const ctx=vm.createContext({identity:{userId:1},currentPage:'reservations',document:{hidden:false},dialog:{open:false},busyWrites:0,calls:0});
vm.runInContext(active+'\n'+policy+'\n'+poll+`\nasync function loadReservations({silent}){if(!silent)throw Error('poll not silent');calls++;}`,ctx);
(async()=>{
  for(const [status,expired,expected] of [['Confirmed',false,true],['Pending',false,true],['Confirmed',true,false],['Pending',1,false],['Completed',false,false],['Cancelled',false,false]]){
    assert.equal(vm.runInContext(`reservationActionable(${JSON.stringify({reservationStatus:status,isExpired:expired})})`,ctx),expected);
  }
  await vm.runInContext('refreshReservationStatuses()',ctx);
  assert.equal(ctx.calls,1);
  for(const [key,value,restore] of [['identity',null,{userId:1}],['currentPage','dashboard','reservations'],['document',{hidden:true},{hidden:false}],['dialog',{open:true},{open:false}],['busyWrites',1,0]]){
    ctx[key]=value; await vm.runInContext('refreshReservationStatuses()',ctx);assert.equal(ctx.calls,1);ctx[key]=restore;
  }
  await vm.runInContext('refreshReservationStatuses()',ctx);assert.equal(ctx.calls,2);
  console.log('UI action policy and polling guards: passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
