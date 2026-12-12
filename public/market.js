const openMarket = (() => {
  const el = id => document.getElementById(id);
  const cycles = document.querySelectorAll('[data-cycle]');
  const up = '#ff7079', down = '#36c7a2', gold = '#ffd36b', blue = '#73c6ff';
  let chart, request = 0, period = 'day', code = '600519', rows = [];
  const color = r => r.close >= r.open ? up : down;

  function inspect(r) {
    el('readout').textContent = [r.time, '开 '+r.open, '高 '+r.high, '低 '+r.low,
      '收 '+r.close, '量 '+r.volume.toLocaleString()+' 手', r.spike ? '◆ 异常放量' : ''].join('　');
  }

  function render(data, refresh) {
    rows = data.bars;
    const latest = rows.at(-1);
    const price = document.createElement('b');
    price.style.color = color(latest);
    price.textContent = latest.close.toFixed(2);
    el('ticker').replaceChildren(data.name+' · '+data.code, price);
    el('marketStatus').textContent = '最新 K 线 '+latest.time+'　共 '+rows.length+' 根';
    inspect(latest);
    const previous = refresh && chart.getOption();
    const zoom = previous?.dataZoom?.[0];
    const visible = chart.getWidth() < 550 ? 48 : period === 'day' ? 85 : 240;
    const times = rows.map(r => period === 'day' ? r.time : r.time.slice(-5));
    const grids = [[12,38],[56,13],[76,13]].map(([top,height]) =>
      ({top:top+'%',height:height+'%',left:8,right:65}));
    const values = key => rows.map(r => r[key] ?? '-');
    const line = (name,key,c,index=0) => ({type:'line',name,data:values(key),
      xAxisIndex:index,yAxisIndex:index,showSymbol:false,color:c,lineStyle:{width:1.4}});
    const bars = (name,key,index,paint) => ({name,type:'bar',xAxisIndex:index,yAxisIndex:index,
      data:rows.map(r=>({value:r[key],itemStyle:{color:paint(r)}})),barMaxWidth:16});
    chart.setOption({
      animation:false, textStyle:{color:'#bbc6cb'},
      legend:{left:0,top:3,itemWidth:16,itemHeight:8,textStyle:{color:'#dae2e4'},
        data:['MA5','MA10','MA20','BOLL上','BOLL下'],
        selected:previous?.legend?.[0]?.selected || {}},
      grid:grids,
      axisPointer:{link:[{xAxisIndex:'all'}]},
      tooltip:{trigger:'axis',confine:true,renderMode:'richText',backgroundColor:'#101416ee',
        textStyle:{color:'#eee',fontSize:12},axisPointer:{type:'cross'},
        formatter:items=>{
          const r=rows[items[0].dataIndex];
          inspect(r);
          return [r.time,'开 '+r.open+'  收 '+r.close,'高 '+r.high+'  低 '+r.low,
            ...items.filter(i=>i.seriesType==='line').map(i=>i.seriesName+'  '+i.value),
            '成交量 '+r.volume+' 手','MACD '+r.macd].join('\n');
        }},
      xAxis:grids.map((_,gridIndex)=>({gridIndex,type:'category',data:times,
        axisLine:{onZero:false,lineStyle:{color:'#485359'}},axisTick:{show:false},
        axisLabel:{show:gridIndex===2,color:'#a7b1b5',hideOverlap:true}})),
      yAxis:grids.map((_,gridIndex)=>({gridIndex,type:'value',position:'right',scale:gridIndex===0,
        splitNumber:gridIndex===0?5:2,splitLine:{lineStyle:{color:'#2b3438'}},
        axisLabel:{hideOverlap:true,formatter:v=>Math.abs(v)>=10000?+(v/10000).toFixed(1)+'万':v}})),
      dataZoom:['inside','slider'].map(type=>({type,xAxisIndex:[0,1,2],minValueSpan:4,
        start:zoom?.start ?? Math.max(0,100-100*visible/rows.length),
        end:zoom?.end ?? 100,bottom:0,height:20,showDetail:false,borderColor:'#384246',
        fillerColor:'#b8de8029',brushSelect:false})),
      graphic:[['成交量（手）','51%'],['MACD (12, 26, 9)    DIF  /  DEA','71%']].map(([text,top])=>
        ({type:'text',left:8,top,style:{text,fill:'#bec9cc',fontSize:13}})),
      series:[
        {type:'candlestick',name:'K 线',data:rows.map(r=>[r.open,r.close,r.low,r.high]),
          itemStyle:{color:up,color0:down,borderColor:up,borderColor0:down}},
        line('MA5','ma5',gold),line('MA10','ma10',blue),line('MA20','ma20','#d39cff'),
        line('BOLL上','upper','#859699'),line('BOLL下','lower','#859699'),
        bars('成交量','volume',1,color),
        {type:'scatter',xAxisIndex:1,yAxisIndex:1,symbol:'diamond',symbolSize:9,color:gold,
          data:rows.map(r=>r.spike?r.volume:'-'),silent:true,z:6},
        bars('MACD','macd',2,r=>r.macd>=0?up:down),
        line('DIF','dif',gold,2),line('DEA','dea',blue,2)
      ]
    },true);
  }

  async function load(refresh=false) {
    const id = ++request;
    if (!refresh) {
      chart.clear();
      rows = [];
      el('ticker').textContent = code;
      el('readout').textContent = '';
      el('marketStatus').textContent = '正在读取腾讯证券行情…';
    }
    try {
      const res = await fetch(api('/api/market/'+encodeURIComponent(code)+'?period='+period));
      const data = await res.json();
      if (id !== request) return;
      if (!res.ok) throw new Error(data.error);
      render(data,refresh);
    } catch (err) {
      if (id === request) el('marketStatus').textContent =
        (rows.length ? '保留上次数据 '+rows.at(-1).time+' · ' : '') + (err.message || '行情加载失败');
    }
  }

  el('marketSearch').onsubmit = e => {
    e.preventDefault();
    code = el('symbol').value;
    load();
  };
  cycles.forEach(button => button.onclick = () => {
    period = button.dataset.cycle;
    cycles.forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
    load();
  });
  return () => {
    if (!chart) {
      chart = echarts.init(el('kchart'));
      chart.on('globalout',()=>{if(rows.length) inspect(rows.at(-1));});
      new ResizeObserver(()=>{if(!el('market').hidden) chart.resize();}).observe(el('kchart'));
      setInterval(()=>{if(period==='m1' && !document.hidden && !el('market').hidden) load(true);},60000);
    }
    chart.resize();
    load();
  };
})();
