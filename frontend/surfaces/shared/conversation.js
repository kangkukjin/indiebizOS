import conversationHeader from './conversation.json';
/* Shared conversation display rules. No task requests, permissions or subscriptions. ES5 for lite. */
(function(root,header){
  var rules={
    header:header,
    pageSize:50,
    day:function(value){var d=value instanceof Date?value:new Date(value||'');function pad(n){return n<10?'0'+n:String(n)}return isNaN(d.getTime())?'':d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())},
    // 화면에서만 펼친다. 페이지 경계와 원문 ID, 다음 요청의 문맥은 원래대로 둔다.
    withInterim:function(rows,snapshot){
      var turn=snapshot && snapshot.turn, live=[], out=[], placed=false;
      if(turn)(snapshot.events||[]).forEach(function(e){
        if(e.type==='interim_text' && typeof e.content==='string')live.push(e.content);
      });
      function add(parts,id,time,final){
        var seen=[];
        (parts||[]).forEach(function(part){
          var text=typeof part==='string' ? part.trim() : '';
          if(!text || seen.indexOf(text)>=0 || (final||'').indexOf(text)>=0)return;
          seen.push(text);
          out.push({id:id+'-interim-'+seen.length,role:'assistant',content:text,timestamp:time,isInterim:true});
        });
      }
      rows.forEach(function(row){
        if(row.role==='assistant'){
          var current=turn && turn.id && row.turn_id===turn.id;
          if(current)placed=true;
          add(row.interim || (current && live),row.id,row.timestamp,row.content);
        }
        out.push(row);
      });
      if(turn && !placed && live.length){
        var time=turn.started_at || (rows.length && rows[rows.length-1].timestamp);
        add(live,turn.id,time ? new Date(time) : new Date(),'');
      }
      return out;
    },
    visibleStart:function(length,start,older){
      var size=this.pageSize;
      return Math.max(0,Math.min(length,start==null?length-size:start-(older?size:0)));
    },
    matchesWord:function(text,query){return String(text||'').toLowerCase().indexOf(String(query||'').toLowerCase().trim())>=0},
    insertWord:function(value,id){return value+(value&&!/\s$/.test(value)?' ':'')+'['+id+']{} '},
    // 한 질문의 DOM은 폴링 중 유지한다. 네트워크 전송과 세션 신원 확인은 각 창이 맡는다.
    questionPanel:function(box,panel,busy,submit){
      var questions=panel && panel.status==='pending' && Array.isArray(panel.questions)
        ? panel.questions.filter(function(q){return q && typeof q.question==='string' && q.question.trim()}) : [];
      var signature=questions.length?JSON.stringify([panel.created_at,questions]):'';
      if(box.questionKey!==signature){
        box.textContent='';
        box.questionKey=signature;
        box.refreshAnswer=null;
        box.scrollTop=0;
      }
      if(!questions.length)return;
      if(box.refreshAnswer){box.refreshAnswer(busy);return;}
      function add(parent,tag,text){
        var el=document.createElement(tag);
        if(text)el.textContent=text;
        parent.appendChild(el);
        return el;
      }
      var form=add(box,'form'),fields=add(form,'div'),locked=busy;
      var readers=questions.map(function(q,index){
        var group=add(fields,'fieldset');
        var legend=add(group,'legend');
        if(q.header)add(legend,'small',q.header);
        add(legend,'strong',q.question);
        var options=Array.isArray(q.options)?q.options.filter(function(o){return o && o.label}):[];
        var choices=options.map(function(opt){
          var label=add(group,'label'),input=add(label,'input');
          input.type=q.multiSelect?'checkbox':'radio';
          input.name='choice-'+index;
          input.value=opt.label;
          var body=add(label,'span');
          add(body,'span',opt.label);
          if(opt.description)add(body,'small',opt.description);
          input.onchange=function(){if(!q.multiSelect)custom.value='';refresh()};
          return input;
        });
        var custom=add(group,'textarea');
        custom.rows=1;custom.maxLength=4000;
        custom.placeholder='직접 입력';
        custom.setAttribute('aria-label',q.question);
        custom.oninput=function(){
          if(!q.multiSelect && custom.value.trim())choices.forEach(function(input){input.checked=false});
          refresh();
        };
        return function(){
          var answers=choices.filter(function(input){return input.checked}).map(function(input){return input.value});
          if(custom.value.trim())answers.push(custom.value.trim());
          return answers.length?(q.header?'**'+q.header+'** ':'')+q.question+'\n'+answers.join(', '):'';
        };
      });
      var button=add(form,'button');
      button.type='submit';
      button.textContent='응답 제출';
      function refresh(){button.disabled=!!locked || !readers.every(function(read){return read()})}
      box.refreshAnswer=function(value){locked=value;refresh()};
      form.onsubmit=function(event){
        event.preventDefault();
        if(button.disabled || box.questionKey!==signature || form.parentNode!==box)return;
        submit('[질문 답변]\n'+readers.map(function(read){return read()}).join('\n\n'),panel.created_at);
      };
      refresh();
    },
    arrange:function(container,ids){
      if(!container)return;
      header.forEach(function(item){var button=document.getElementById(ids[item.id]);if(button){button.textContent=(item.prefix||'')+(root.__ui?root.__ui.source('conversation',item.label):item.label);container.appendChild(button)}});
    }
  };
  root.getConversation=function(){return rules};
})(typeof window!=='undefined'?window:globalThis,conversationHeader);
/* --- ESM export (classic-script hosts omit only this tail) --- */
function getConversation(){return (typeof window!=='undefined'?window:globalThis).getConversation()}
export {getConversation};
