"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor() {
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.disabled = false;
    this.handlers = {};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { (this.handlers[name]||=[]).push(callback); }
  get clientWidth() { return 800; }
  fire(name, event) { for(const callback of this.handlers[name]||[])callback(event); }
  setPointerCapture(id) { this.capturedPointer=id; }
  releasePointerCapture(id) { assert.equal(this.capturedPointer,id);this.capturedPointer=null; }
  getScreenCTM() { return {inverse:()=>({})}; }
  scrollIntoView() {}
}

class Layer {
  constructor() { this.layers=new Set(); }
  addTo(map) { map.layers?.add(this); return this; }
  on() { return this; }
  clearLayers() { this.layers.clear(); return this; }
  setLatLngs() { return this; }
  setLatLng(location) { this.location=location; return this; }
  bindTooltip() { return this; }
  bindPopup(popup) { this.popup=popup; return this; }
  getBounds() { return {pad() { return this; }}; }
  setOpacity(opacity) { this.opacity=opacity; return this; }
  setUrl(url) { this.url=url; return this; }
  addLayer(layer) { this.layers.add(layer); return this; }
  removeLayer(layer) { this.layers.delete(layer); return this; }
  hasLayer(layer) { return this.layers.has(layer); }
}

async function main() {
  const nodes = new Map();
  const element = id => {
    if (!nodes.has(id)) nodes.set(id, new Element());
    return nodes.get(id);
  };
  element("map").dataset.center = "[52.26084998269849,4.476727057963672]";
  element("top").value = "20";
  element("bottom").value = "-30";
  element("bore-buffer").value = "250";
  element("mode").value = "lithology";
  element("app-config").dataset.basemaps = '["osm","aerial"]';
  const timers = new Map(), requests = [], jobs = new Map(), jobBodies = new Map();
  let nextTimer = 0, mapCount = 0, complete = false, salinityMapError=false, nomenclatorError=false;
  const mapBounds={west:4.4,east:4.5,south:52.2,north:52.3};
  const inventory = {
    status:"ok", source:"Synthetic test fixture", created:"2026-11-12", crs:"EPSG:28992",
    bbox:[92000,474000,94000,476000], buffer_m:250, locations:[], sources:[],
    boreholes:[], warnings:[], failures:[], searched_wells:0, line_valid:false,
  };
  const context = vm.createContext({
    console, AbortController, DOMException,
    DOMPoint:class {
      constructor(x,y){this.x=x;this.y=y;}
      matrixTransform(){return this;}
    },
    document:{
      getElementById:element, createElement:()=>new Element(),
      createElementNS:()=>new Element(), createTextNode:value=>value,
    },
    setTimeout(callback, delay) { const id=++nextTimer; timers.set(id,{callback,delay}); return id; },
    clearTimeout(id) { timers.delete(id); },
    requestAnimationFrame(callback) { callback(); },
    L:{
      canvas:()=>({}), latLngBounds:points=>({points,pad(){return this;}}),
      map() {
        mapCount++;
        return {
          layers:new Set(), handlers:{}, setView(){return this;},
          on(events,callback){for(const event of events.split(/\s+/))(this.handlers[event]||=[]).push(callback);return this;},
          fire(event,payload){for(const callback of this.handlers[event]||[])callback(payload);},
          getCenter:()=>({lat:52.26,lng:4.47}), getZoom:()=>13,
          getBounds:()=>({getWest:()=>mapBounds.west,getEast:()=>mapBounds.east,getSouth:()=>mapBounds.south,getNorth:()=>mapBounds.north}),
          invalidateSize(){}, fitBounds(bounds){this.fitted=bounds;this.fire("moveend",{});}, panTo(){},
          hasLayer(layer){return this.layers.has(layer);},
          getContainer(){return this.container||=new Element();},
          panes:{}, createPane(name){return this.panes[name]=new Element();}, getPane(name){return this.panes[name];},
          removeLayer(layer){this.layers.delete(layer);},
          distance(a,b){return Math.hypot(a[0]-b[0],a[1]-b[1])*111000;},
        };
      },
      tileLayer:Object.assign((url,options)=>Object.assign(new Layer(),{url,options,opacity:options?.opacity??1}),
        {wms:(url,options)=>Object.assign(new Layer(),{url,options,wms:true,opacity:options?.opacity??1})}), polyline:()=>new Layer(), layerGroup:()=>new Layer(),
      circleMarker:()=>new Layer(), marker:()=>new Layer(), divIcon:()=>({}),
      control:{layers:(base,overlays)=>{
        const container=new Element();context.layerControl={base:Object.keys(base),overlays:Object.keys(overlays),container};
        return Object.assign(new Layer(),{getContainer:()=>container});
      }},
      DomEvent:{disableClickPropagation(){},disableScrollPropagation(){}},
    },
    async fetch(url, options) {
      // The server-status line polls on its own; it is answered here and not counted as a data request.
      if (url==="/api/status") {
        if (context.serverDown) throw new TypeError("Failed to fetch");
        if (context.serverTimeout) throw new DOMException("The operation was aborted.","AbortError");
        return {ok:true,status:200,json:async()=>context.serverStatusFixture||{status:"idle",running:[],queued:[],warming_up:false,warm_up_stage:"ready",uptime_s:60}};
      }
      assert.ok(mapCount>0, "The map must be created before any API request.");
      if (url.startsWith("/api/paleo/identify")) return {ok:true,status:200,json:async()=>({year:Number(new URL(url,"http://x").searchParams.get("year")),unit:"Veengebied",colour:"#A15452"})};
      // LHM map layers: info, isohypses for the view and values at the cursor (not data requests).
      if (url==="/api/lhm-map/info") return {ok:true,status:200,json:async()=>({status:"ok",year:2020,version:"lv1",ready:true,
        source:"LHM4.1-ZZ V35kpslr, 2020.",
        products:[{key:"seepage",label:"Seepage / infiltration (base of layer 10)",unit:"mm/d",breaks:[-1,0,1],colours:["#a","#b","#c","#d"],
            legend:[{label:"> 1 mm/d (seepage)",colour:"#d"},{label:"< -1 mm/d (infiltration)",colour:"#a"}]},
          {key:"head-1",label:"Head, 1st aquifer (layers 11-20)",unit:"m NAP",breaks:[0],colours:["#e","#f"],legend:[{label:"> 0 m",colour:"#f"},{label:"< 0 m",colour:"#e"}]}],
        aquifers:[{key:"1",name:"1st aquifer",label:"1st aquifer (layers 11-20)",layers:[11,20]},{key:"2",name:"2nd aquifer",label:"2nd aquifer (layers 22-30)",layers:[22,30]}]})};
      if (url.startsWith("/api/lhm-map/contours")) { context.lhmContourUrls.push(url); return {ok:true,status:200,json:async()=>({aquifer:"1",interval:.5,
        lines:[{level:-1,paths:[[[52.2,4.4],[52.21,4.41]]]},{level:-0.5,paths:[[[52.2,4.5],[52.21,4.51]],[[52.3,4.5],[52.31,4.51]]]}]})}; }
      if (url.startsWith("/api/lhm-map/identify")) return {ok:true,status:200,json:async()=>({year:2020,seepage_mm_d:0.53,heads:{"1":-5.41,"2":-4.64}})};
      if (url.startsWith("https://service.pdok.nl/rws/ahn/wms")) return {ok:true,status:200,json:async()=>({features:[{properties:{value_list:"-1.234"}}]})};
      requests.push({url,options});
      if (options?.method==="POST") {
        assert.equal(options.headers.Prefer,"respond-async");
        const id=(jobs.size+1).toString(16).padStart(32,"0");
        jobs.set(id,url);jobBodies.set(id,JSON.parse(options.body));
        return {ok:true,status:202,json:async()=>({job_id:id,status:"queued"})};
      }
      const id=url.split("/").at(-1), endpoint=jobs.get(id);
      if (!complete) return {ok:true,status:202,json:async()=>({job_id:id,status:"running"})};
      if (endpoint==="/api/error") return {ok:false,status:400,json:async()=>({error:"Synthetic query failure"})};
      if (endpoint==="/api/salinity") return {ok:true,status:200,json:async()=>context.salinityFixture};
      if (endpoint==="/api/head-cache/refresh") return {ok:true,status:200,json:async()=>({status:"ok",removed_entries:12})};
      if (endpoint==="/api/geology-cache/refresh") return {ok:true,status:200,json:async()=>({status:"ok",removed_entries:7})};
      if (endpoint==="/api/nomenclator/refresh") return nomenclatorError
        ?{ok:false,status:500,json:async()=>({error:"Synthetic DINOloket failure"})}
        :{ok:true,status:200,json:async()=>({status:"ok",retrieved_at:"2026-11-12T00:00:00Z",formation_count:41,failed_formations:[],source:"TNO - DINOloket"})};
      if (endpoint==="/api/salinity-locations") return salinityMapError
        ?{ok:false,status:500,json:async()=>({error:"Synthetic salinity map failure"})}
        :{ok:true,status:200,json:async()=>context.salinityLocationsFixture};
      if (endpoint==="/api/lhm-section") return {ok:true,status:200,json:async()=>
        context.lhmFixtureForYear?context.lhmFixtureForYear(jobBodies.get(id).year):context.lhmFixture};
      if (endpoint==="/api/lhm-cache/refresh") return {ok:true,status:200,json:async()=>({status:"ok",removed_entries:4})};
      if (endpoint==="/api/section") return {ok:true,status:200,json:async()=>context.sectionFixture};
      if (endpoint==="/api/heads") return {ok:true,status:200,json:async()=>context.fixture};
      if (endpoint==="/api/borehole") return {ok:true,status:200,json:async()=>context.boreholeApiFixture};
      return {ok:true,status:200,json:async()=>({...inventory})};
    },
  });
  const html=fs.readFileSync(path.join(__dirname,"geology_viewer.html"),"utf8");
  assert.match(html,/<button id="data-chat-send" disabled/,"Chat cannot send questions without an approved AI service.");
  assert.ok(html.includes("Questions cannot be sent and no data is transmitted."));
  assert.ok(html.includes("not raw measurement series"));
  assert.match(html,/<section class="card" aria-labelledby="data-chat-title" hidden>/,"The AI chat card is hidden for now.");
  const manualTools=html.split('<details id="manual-tools">')[1].split("</details>")[0];
  for(const id of ["load-bores","refresh-geology-cache","load-nomenclator","load-heads","refresh-head-cache","load-salinity","load-lhm","refresh-lhm-cache"])
    assert.ok(manualTools.includes(`id="${id}"`),`${id} must be folded into the collapsed Manual loading and caches section.`);
  for(const url of ["tile.openstreetmap.org","service.pdok.nl/hwh/luchtfotorgb","World_Imagery/MapServer"])
    assert.ok(html.includes(url),`Basemap ${url} must be offered in the map layer control.`);
  const script=html.split("<script>")[1].split("</script>")[0];
  new vm.Script(script).runInContext(context);
  const flush=async()=>{for(let i=0;i<30;i++)await Promise.resolve();};
  // The section's floating panels: legend labels, the offered layer keys, and ticking one.
  const sectionLegendLabels=()=>JSON.parse(vm.runInContext("JSON.stringify(sectionLegendItems.map(([label])=>label))",context));
  const sectionLayerBoxes=()=>vm.runInContext("sectionLayersPanel.body.children[0].children.map(label=>label.children[0])",context);
  const sectionLayerKeys=()=>JSON.parse(JSON.stringify(sectionLayerBoxes().map(box=>box.dataset.layer)));
  const toggleSectionLayer=key=>{const box=sectionLayerBoxes().find(b=>b.dataset.layer===key);box.checked=!box.checked;box.fire("change");};
  // tick(1000) is one background-job poll step; polling backs off from 150 ms to 1 s, so it
  // also fires those shorter poll delays (every other timer uses 0, 250 or 30000 ms).
  const isPollDelay=delay=>delay>0&&delay<1000&&delay!==250;
  const tick=async delay=>{
    for(const [id,timer] of [...timers])
      if(timer.delay===delay||(delay===1000&&isPollDelay(timer.delay))){timers.delete(id);timer.callback();}
    await flush();
  };
  assert.equal(mapCount,1);
  // Server status line: green when idle, yellow with the running/queued work, red when down.
  await flush();
  assert.equal(element("server-status").dataset.state,"live");
  context.serverStatusFixture={status:"busy",running:[{label:"Borelog BHR-G BHR000000390869",seconds:3}],
    queued:[{label:"AHN ground level along the line",seconds:1}],warming_up:false,warm_up_stage:"ready",uptime_s:600};
  await vm.runInContext("pollServerStatus()",context);
  assert.equal(element("server-status").dataset.state,"busy");
  assert.equal(element("server-status-dot").dataset.state,"busy","The title-bar circle shows the same state.");
  element("server-status-dot").fire("mouseenter");
  const busyText=element("server-status-detail").textContent;
  assert.ok(busyText.includes("Now working on:\n• Borelog BHR-G BHR000000390869 (running 3 s)")
    &&busyText.includes("Lined up next:\n• AHN ground level along the line (waiting 1 s)"),
    "Hovering the status shows what the server is doing now and what is lined up.");
  element("server-status-dot").fire("mouseleave");
  // A check that times out is "slow" (yellow), not a crash, until nothing has come back for 45 s.
  context.serverTimeout=true;
  await vm.runInContext("pollServerStatus()",context);
  await vm.runInContext("pollServerStatus()",context);
  assert.equal(element("server-status").dataset.state,"slow","Slow answers are not an outage.");
  vm.runInContext("serverStatus.lastContact=Date.now()-50000",context);
  await vm.runInContext("pollServerStatus()",context);
  assert.equal(element("server-status").dataset.state,"down","45 s without any answer is an outage.");
  context.serverTimeout=false;context.serverStatusFixture=null;
  await vm.runInContext("pollServerStatus()",context);
  assert.equal(element("server-status").dataset.state,"live");
  // A refused connection (the server is gone) is an outage after two checks.
  context.serverDown=true;
  await vm.runInContext("pollServerStatus()",context);
  assert.equal(element("server-status").dataset.state,"slow","One refused check is not yet an outage.");
  await vm.runInContext("pollServerStatus()",context);
  assert.equal(element("server-status").dataset.state,"down");
  assert.equal(element("server-status-alert").hidden,false);
  assert.ok(element("server-status-alert").textContent.includes("crashed")&&element("server-status-alert").textContent.includes("pixi run start"));
  context.serverDown=false;context.serverStatusFixture=null;
  await vm.runInContext("pollServerStatus()",context);
  assert.equal(element("server-status").dataset.state,"live");
  assert.equal(element("server-status-alert").hidden,true);
  // [map] basemaps chooses the basemaps; background maps come before the measurements, split by a line.
  const control=JSON.parse(vm.runInContext("JSON.stringify({base:layerControl.base,overlays:layerControl.overlays,className:layerControl.container.className})",context));
  assert.deepEqual(control.base,["OpenStreetMap","Aerial photo (PDOK, current)"],"Only the configured basemaps are offered.");
  assert.deepEqual(control.overlays,["AHN elevation (PDOK)","LHM fresh-salt model (present day)","Paleogeography (Vos et al.)",
    "BRO borehole locations","Groundwater heads (2000-present)","Salinity measurement locations"]);
  assert.equal(control.className,"layers-split-3","A line separates the three background maps from the measurements.");
  // The layer selection and legend float on the map; the legend lists only ticked layers.
  const mapPanels=vm.runInContext("map.getContainer().children",context);
  assert.deepEqual(JSON.parse(JSON.stringify(mapPanels.map(panel=>panel.id))),["map-layers-panel","map-legend-panel"]);
  const legendLabels=()=>JSON.parse(vm.runInContext("JSON.stringify(mapLegendEntries().map(([label])=>label))",context));
  assert.deepEqual(legendLabels(),[],"With no data layer ticked, the legend lists nothing.");
  vm.runInContext("map.layers.add(headMarkers);map.fire('overlayadd',{layer:headMarkers})",context);
  assert.deepEqual(legendLabels(),["Groundwater well, BRO (filters with data since 2000)",
    "Groundwater well only in the DINO archive","Under review"]);
  vm.runInContext("map.layers.add(salinityMarkers)",context);
  for(const label of ["Salinity analysis site (ANA)","Salinity geophysical site","Salinity analysis + geophysics"])
    assert.ok(legendLabels().includes(label),"Salinity symbols must appear in the legend when their layer is shown.");
  assert.ok(!legendLabels().includes("BHR-G geological borehole"),"Unticked borehole layer must not be in the legend.");
  vm.runInContext("map.layers.delete(headMarkers);map.layers.delete(salinityMarkers);map.fire('overlayremove',{})",context);
  // Paleogeography: a time slice in a floating panel, over the basemap; the legend lists that
  // slice's units.
  vm.runInContext(`paleo.data={status:"ok",version:"v1",river_colour:"#1f4f8c",source:"Vos et al.",slices:[
    {year:-9000,label:"9000 BC",rivers:false,legend:[{label:"Veengebied",colour:"#A15452"}]},
    {year:2000,label:"2000 AD",rivers:true,legend:[{label:"Stuifzand",colour:"#BED2FF"},{label:"Veengebied",colour:"#A15452"}]}]};
    map.layers.add(paleoGroup);map.fire("overlayadd",{layer:paleoGroup});`,context);
  await flush();
  assert.equal(vm.runInContext("paleo.layer.url",context),"/api/paleo/tiles/2000/{z}/{x}/{y}.png?v=v1","Paleo starts at the present.");
  assert.deepEqual(legendLabels(),["Paleogeography 2000 AD","Stuifzand","Veengebied","Waterlopen (watercourses)"]);
  vm.runInContext("selectPaleoSlice(0)",context);
  assert.equal(vm.runInContext("paleo.layer.url",context),"/api/paleo/tiles/-9000/{z}/{x}/{y}.png?v=v1");
  assert.deepEqual(legendLabels(),["Paleogeography 9000 BC","Veengebied"],"The legend follows the time slice.");
  assert.equal(vm.runInContext("paleo.layer.opacity",context),.7);
  vm.runInContext("paleo.controls.opacity.value='40';paleo.controls.opacity.handlers.input[0]()",context);
  assert.equal(vm.runInContext("paleo.layer.opacity",context),.4,"The opacity slider sets the paleogeography's opacity.");
  assert.equal(vm.runInContext("map.getPane('paleo').style.zIndex",context),"250","Paleogeography is drawn over the basemap.");
  // Hovering the map shows a tooltip with the unit under the cursor (and AHN when shown).
  vm.runInContext("map.layers.add(ahnLayer)",context);
  vm.runInContext("map.fire('mousemove',{latlng:{lat:52.26,lng:4.47},containerPoint:{x:100,y:50}})",context);
  await tick(1000);await flush();
  const hoverTip=vm.runInContext("mapHover.tip",context);
  assert.equal(hoverTip.hidden,false,"A tooltip appears where the mouse rests.");
  assert.deepEqual(JSON.parse(JSON.stringify(hoverTip.children.map(row=>row.children.at(-1)))),
    ["9000 BC: Veengebied","AHN ground level: -1.23 m NAP"],"It names the paleo unit and the AHN ground level.");
  assert.equal(hoverTip.style.left,"114px");
  vm.runInContext("map.fire('mouseout',{})",context);
  assert.equal(hoverTip.hidden,true,"Leaving the map hides the tooltip.");
  vm.runInContext("map.layers.delete(ahnLayer)",context);
  vm.runInContext("map.layers.delete(paleoGroup);map.fire('overlayremove',{layer:paleoGroup})",context);
  assert.equal(vm.runInContext("paleo.panel.panel.style.display",context),"none");
  assert.deepEqual(legendLabels(),[]);
  // AHN ground level: a PDOK WMS layer (0.5 m DTM) over the basemap, with a condensed legend.
  assert.equal(vm.runInContext("ahnLayer.wms&&ahnLayer.options.layers",context),"dtm_05m");
  vm.runInContext("map.layers.add(ahnLayer);map.fire('overlayadd',{layer:ahnLayer})",context);
  const ahnLabels=legendLabels();
  assert.equal(ahnLabels[0],"AHN ground level (DTM)");
  assert.deepEqual([ahnLabels[1],ahnLabels.at(-1)],["-5 m NAP or lower","100 m or higher"]);
  vm.runInContext("map.layers.delete(ahnLayer);map.fire('overlayremove',{layer:ahnLayer})",context);
  assert.deepEqual(legendLabels(),[]);
  // LHM (present day): one map layer; colour map, isohypses and opacity in its own panel.
  context.lhmContourUrls=[];
  vm.runInContext("map.layers.add(lhmGroup);map.fire('overlayadd',{layer:lhmGroup})",context);
  await flush();
  assert.equal(vm.runInContext("lhmMap.layer.url",context),"/api/lhm-map/tiles/seepage/{z}/{x}/{y}.png?v=lv1","Seepage is the default colour map.");
  assert.equal(vm.runInContext("map.getPane('lhm').style.zIndex",context),"240");
  assert.deepEqual(legendLabels(),["LHM 2020: Seepage / infiltration (base of layer 10)","> 1 mm/d (seepage)","< -1 mm/d (infiltration)"]);
  vm.runInContext("lhmMap.controls.aquifer.value='1';lhmMap.controls.aquifer.handlers.change[0]()",context);
  await tick(0);await flush();
  assert.equal(context.lhmContourUrls.length,1);
  assert.ok(context.lhmContourUrls[0].includes("aquifer=1")&&context.lhmContourUrls[0].includes("bbox=")&&context.lhmContourUrls[0].includes("interval=auto"));
  assert.equal(vm.runInContext("lhmMap.contours.layers.size",context),3,"One line per contour path.");
  assert.equal(legendLabels().at(-1),"Isohypses, 1st aquifer (layers 11-20), every 0.5 m");
  assert.equal(vm.runInContext("lhmMap.controls.contourStatus.textContent",context),"Isohypses every 0.5 m (1st aquifer (layers 11-20)).");
  vm.runInContext("map.fire('moveend',{})",context);await tick(300);await flush();
  assert.equal(context.lhmContourUrls.length,2,"Panning or zooming redraws the isohypses for the new view.");
  vm.runInContext("map.fire('mousemove',{latlng:{lat:52.26,lng:4.47},containerPoint:{x:100,y:50}})",context);
  await tick(150);await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(vm.runInContext("mapHover.tip",context).children.map(row=>row.children.at(-1)))),
    ["LHM 2020 seepage (upward): 0.53 mm/d","LHM 2020 head, 1st aquifer: -5.41 m NAP"]);
  vm.runInContext("lhmMap.controls.product.value='head-1';lhmMap.controls.product.handlers.change[0]()",context);
  assert.equal(vm.runInContext("lhmMap.layer.url",context),"/api/lhm-map/tiles/head-1/{z}/{x}/{y}.png?v=lv1");
  assert.equal(legendLabels()[0],"LHM 2020: Head, 1st aquifer (layers 11-20)");
  vm.runInContext("lhmMap.controls.product.value='';lhmMap.controls.product.handlers.change[0]()",context);
  assert.equal(vm.runInContext("lhmGroup.hasLayer(lhmMap.layer)",context),false,"No colour map: only the isohypses stay.");
  vm.runInContext("lhmMap.controls.aquifer.value='';lhmMap.controls.aquifer.handlers.change[0]()",context);
  assert.equal(vm.runInContext("lhmMap.contours.layers.size",context),0);
  vm.runInContext("map.layers.delete(lhmGroup);map.fire('overlayremove',{layer:lhmGroup})",context);
  assert.equal(vm.runInContext("lhmMap.panel.panel.style.display",context),"none");
  assert.deepEqual(legendLabels(),[]);
  vm.runInContext("lhmMap.product='seepage'",context);
  // A folded panel hides its body; the fold button toggles it.
  const legendPanel=mapPanels[1],fold=legendPanel.children[0].children[1];
  assert.equal(legendPanel.className,"map-panel");
  fold.handlers.click[0]();
  assert.equal(legendPanel.className,"map-panel collapsed");
  fold.handlers.click[0]();
  for(const layer of ["boreMarkers","headMarkers","salinityMarkers"])
    assert.equal(vm.runInContext(`map.hasLayer(${layer})`,context),false,
      `${layer} must start unchecked; the map opens with all data-type layers off.`);
  assert.equal(requests.length,0,"Map initialization must not wait for /api/config.");
  assert.equal(element("example").disabled,false);
  await tick(250);
  assert.deepEqual(requests.map(request=>request.url).sort(),["/api/head-locations","/api/locations"]);
  assert.equal(vm.runInContext("locationsLoading",context),true);
  // The cross-section card is always there: an empty placeholder frame until data arrives.
  const placeholder=()=>{
    const node=element("combined-chart").children[0];
    return node?.attributes?.["data-source"]==="section-placeholder"?node.children.find(child=>child.attributes?.["font-size"]==="16").textContent:null;
  };
  vm.runInContext("syncControls();",context);
  assert.notEqual(element("combined-results").hidden,true,"The cross-section card must be visible before any line is drawn.");
  assert.equal(placeholder(),"Draw a line on the map to show the cross-section here.");
  vm.runInContext("coordinates=[[52.26,4.46],[52.26,4.48]];syncControls();",context);
  assert.equal(placeholder(),"Loading the cross-section...",
    "With a line drawn but no section data yet, the placeholder must say the section is loading.");
  assert.equal(element("analyze").disabled,false,"Background location lookups must not disable transect analysis.");
  assert.equal(element("load-heads").disabled,false);
  assert.equal(element("load-salinity").disabled,false);
  complete=true;
  await tick(1000);
  assert.equal(vm.runInContext("locationsLoading",context),false);
  assert.ok(!requests.some(request=>request.url==="/api/borehole"||request.url==="/api/heads"),
    "Initial map loading must not request lithology or head measurements.");

  const headSearches=()=>requests.filter(request=>request.url==="/api/head-locations").length;
  vm.runInContext("queueLocations();",context);
  await tick(250);await tick(1000);
  assert.equal(headSearches(),1,"Changing only the line should reuse a complete head inventory.");
  inventory.status="partial";
  element("load-bores").onclick();
  await tick(250);await tick(1000);
  assert.equal(headSearches(),2,"Manual reload must retry the head inventory at unchanged bounds.");
  assert.equal(vm.runInContext("headLocationBoundsKey",context),"",
    "An incomplete head inventory must not be cached as a complete search.");
  inventory.status="ok";
  vm.runInContext("queueLocations();",context);
  await tick(250);await tick(1000);
  assert.equal(headSearches(),3,"An incomplete inventory must be retried on the next location refresh.");

  context.salinityLocationsFixture={
    ...inventory,excluded:{},locations:[
      {location:"Analysis site",latitude:52.26,longitude:4.46,typecodes:["ANA"],record_count:4,elevation_min_m_nap:-20,elevation_max_m_nap:-5},
      {location:"Geophysical site",latitude:52.26,longitude:4.47,typecodes:["BL","VES"],record_count:100,elevation_min_m_nap:-100,elevation_max_m_nap:0},
      {location:"Mixed site",latitude:52.27,longitude:4.48,typecodes:["ANA","BL"],record_count:20,elevation_min_m_nap:null,elevation_max_m_nap:null},
    ],
  };
  const siteSearches=()=>requests.filter(request=>request.url==="/api/salinity-locations");
  assert.equal(siteSearches().length,0,"Salinity location layer must be opt-in.");
  vm.runInContext('coordinates=[];salinityMarkers.addTo(map);map.fire("overlayadd",{layer:salinityMarkers});',context);
  assert.equal(element("reload-salinity-locations").disabled,false);
  await tick(250);await tick(1000);
  assert.equal(siteSearches().length,1);
  assert.deepEqual(Object.keys(JSON.parse(siteSearches()[0].options.body)),["bounds"],
    "Viewport salinity sites must not require a transect or request concentration data.");
  assert.equal(vm.runInContext("salinityMarkers.layers.size",context),3);
  assert.ok(element("map-salinity-status").textContent.includes("3 salinity"));
  const popup=vm.runInContext("[...salinityMarkers.layers][1].popup",context);
  assert.ok(popup.children.some(node=>node.textContent?.includes("BL, VES")));
  assert.ok(popup.children.some(node=>node.textContent?.includes("100 source")));
  vm.runInContext("queueSalinityLocations();",context);await tick(250);
  assert.equal(siteSearches().length,1,"Unchanged viewport must reuse grouped site metadata.");
  salinityMapError=true;
  element("reload-salinity-locations").onclick();await tick(250);await tick(1000);
  assert.equal(element("map-salinity-status").className,"error");
  assert.ok(element("map-salinity-status").textContent.includes("Synthetic salinity map failure"));
  salinityMapError=false;
  element("reload-salinity-locations").onclick();await tick(250);await tick(1000);
  assert.equal(element("map-salinity-status").className,"muted");
  complete=false;mapBounds.west=4.41;
  vm.runInContext("queueSalinityLocations();",context);await tick(250);
  assert.equal(vm.runInContext("salinityLocationsLoading",context),true);
  vm.runInContext('map.removeLayer(salinityMarkers);map.fire("overlayremove",{layer:salinityMarkers});',context);
  assert.equal(element("reload-salinity-locations").disabled,true);
  complete=true;await tick(1000);
  assert.ok(element("map-salinity-status").textContent.includes("hidden"),
    "A completed stale query must not overwrite disabled-layer status.");
  assert.equal(vm.runInContext("salinityLocationsLoading",context),false);
  const disabledSearchCount=siteSearches().length;
  vm.runInContext("queueSalinityLocations();",context);await tick(250);
  assert.equal(siteSearches().length,disabledSearchCount,"Disabled map layer must stop viewport lookups.");
  mapBounds.west=4.4;
  vm.runInContext("coordinates=[[52.26,4.46],[52.26,4.48]];syncControls();",context);

  context.fixture={
    ...inventory, period_end:"2026-11-12T10:00:00Z", top:20, bottom:-30, length_m:1000,
    coordinates_wgs84:[[4.46,52.26],[4.48,52.26]], map_trace:[],
    flow:{summary:["Synthetic flow summary"],warnings:[],lateral:[],vertical:[]},
    filters:[{
      id:"SYNTHETIC_1",well_id:"SYNTHETIC",tube_nr:1,latitude:52.26,longitude:4.47,
      first_date:"2001-01-01",last_date:"2026-01-01",under_review:false,
      screen_top_m_nap:-5,screen_bottom_m_nap:-7,screen_mid_m_nap:-6,median_m_nap:1.5,
      distance_m:500,offset_m:0,count:3,downloaded_count:3,
      first_measurement:"2001-01-01",last_measurement:"2026-01-01",
      qualifier_counts:{goedgekeurd:3},warnings:[],
    },{
      // A deeper screen at the same well, below any LHM layer defined at this position (the
      // reported bug: this screen must still be drawn, just without a comparison triangle).
      id:"SYNTHETIC_2",well_id:"SYNTHETIC",tube_nr:2,latitude:52.26,longitude:4.47,
      first_date:"2001-01-01",last_date:"2026-01-01",under_review:false,
      screen_top_m_nap:-24,screen_bottom_m_nap:-26,screen_mid_m_nap:-25,median_m_nap:.8,
      distance_m:500,offset_m:0,count:3,downloaded_count:3,
      first_measurement:"2001-01-01",last_measurement:"2026-01-01",
      qualifier_counts:{goedgekeurd:3},warnings:[],
    }],
  };
  vm.runInContext("headReport=fixture;renderHeads();",context);
  vm.runInContext("headLocations={...fixture,locations:fixture.filters,failures:[],warnings:[]};renderHeadLocations();",context);
  const headMarker=vm.runInContext("[...headMarkers.layers][0]",context);
  assert.equal(typeof headMarker.popup,"function","Head popup DOM must be deferred until the marker opens.");
  assert.ok(headMarker.popup().children.some(node=>node.textContent?.includes("Median head: 1.50")));
  assert.equal(element("head-results").hidden,false);
  assert.notEqual(element("combined-results").hidden,true);
  const svg=element("combined-chart").children[0];
  const headLayer=svg.children.find(node=>node.attributes?.["data-source"]==="heads");
  const glyph=headLayer.children[0];
  const circle=glyph.children.find(node=>node.attributes?.cy!==undefined);
  assert.equal(Number(circle.attributes.cy),196.8,"Median label must be anchored at the screen midpoint.");
  const diamond=glyph.children.find(node=>node.attributes?.d);
  assert.ok(diamond.attributes.d.startsWith("M585 140.8"),"Head diamond must use head elevation, not screen elevation.");
  assert.ok(glyph.children.some(node=>node.textContent==="h=1.50 m"));

  context.lhmFixture={
    status:"ok",source:"C:\\data\\LHM\\run",
    requested_year:2020,year:2020,available_years:[2020,2078,2129,2205,2277],
    sea_level_rise_m:0,sea_level_rise_by_year:{"2020":0,"2078":.5,"2129":1,"2205":2,"2277":3},
    retrieved_at:"2026-11-12T00:00:00Z",from_cache:false,
    coordinates_wgs84:context.fixture.coordinates_wgs84,map_trace:[],length_m:1000,top:20,bottom:-30,
    distance:[0,500,1000],
    layers:[
      {layer:1,top:[0,0,0],bottom:[-10,-10,-10],head:[1.0,1.2,1.1],head_fresh:[1.0,1.2,1.1],chloride_g_l:[.1,.1,.1]},
      {layer:2,top:[-10,-10,-10],bottom:[-20,-20,-20],head:[.5,.6,null],head_fresh:[.5,.6,null],chloride_g_l:[5,5,null]},
    ],
    streamlines:[[[0,-5],[500,-8],[1000,-12]]],
    warnings:["LHM results are shown for 2020 (LHM4.1-ZZ V35kpslr transient run); select a different year to compare other timesteps/sea-level scenarios."],
  };
  element("mode").value="lhm";element("mode").onchange();
  await tick(250);await tick(1000);
  assert.ok(requests.some(request=>request.url==="/api/lhm-section"),"Switching to LHM mode must auto-load it once.");
  const firstLhmRequest=requests.find(request=>request.url==="/api/lhm-section");
  assert.equal(JSON.parse(firstLhmRequest.options.body).year,2020,"The first LHM request must use the default/placeholder year.");
  assert.equal(element("lhm-results").hidden,false);
  assert.equal(element("download-lhm").disabled,false);
  assert.deepEqual(Array.from(element("lhm-year").children,o=>o.value),["2020","2078","2129","2205","2277"],
    "The year dropdown must be populated from available_years after a successful load.");
  assert.deepEqual(Array.from(element("lhm-year").children,o=>o.textContent).slice(0,2),
    ["2020 (sea level 0 m)","2078 (sea level +0.5 m)"],"Each year option must show its sea level.");
  assert.equal(element("lhm-year").value,"2020");
  assert.equal(element("lhm-play").disabled,false,"The year movie is available once several years exist.");
  // This load's own .finally() queues a follow-on auto-load step (geology/salinity, not set up
  // by this test's fixtures); cancel it so it cannot fire during a later, unrelated tick() call
  // (the same pattern used elsewhere in this file for this exact situation).
  vm.runInContext("autoLoadGeneration++;clearTimeout(autoLoadTimer);",context);
  const lhmSvg=element("combined-chart").children[0];
  const lhmLayer=lhmSvg.children.find(node=>node.attributes?.["data-source"]==="lhm");
  assert.equal(lhmLayer.children.length,6,"Two layers times three sample positions must each draw a cell.");
  const sampleRect=lhmLayer.children[1];
  assert.ok(sampleRect.children[0].textContent.includes("LHM layer 1"));
  assert.ok(sampleRect.children[0].textContent.includes("head=1.200"));
  assert.ok(sampleRect.children[0].textContent.includes("Cl=0.1000"));
  const streamGroup=lhmSvg.children.find(node=>node.attributes?.["data-source"]==="lhm-streamlines");
  assert.ok(streamGroup,"Streamlines must be drawn by default.");
  assert.equal(streamGroup.children.length,1);
  const screensGroup=lhmSvg.children.find(node=>node.attributes?.["data-source"]==="lhm-head-screens");
  assert.equal(screensGroup.children.length,2,
    "Every loaded screen must be drawn, including one with no matching LHM layer at this position.");
  const comparisonGroup=lhmSvg.children.find(node=>node.attributes?.["data-source"]==="lhm-head-comparison");
  assert.equal(comparisonGroup.children.length,2,
    "Every screen with a median head gets the same circle/diamond glyph as in the lithology section.");
  const [comparedGlyph,uncomparedGlyph]=comparisonGroup.children;
  assert.ok(comparedGlyph.children[0].textContent.includes("BRO median head 1.50")
    &&comparedGlyph.children[0].textContent.includes("LHM layer 1 head 1.20"));
  assert.ok(comparedGlyph.children[0].textContent.includes("LHM lower"),
    "LHM head (1.20) below the BRO median (1.50) must be reported as lower.");
  const comparedCircle=comparedGlyph.children.find(node=>node.attributes?.cy!==undefined);
  assert.ok(comparedCircle.attributes.fill.startsWith("hsl(216"),
    "A lower LHM head than BRO must colour the screen's circle on the blue side of the diverging scale.");
  assert.ok(comparedGlyph.children.some(node=>node.attributes?.d?.includes("l5 5 -5 5 -5 -5Z")),
    "The BRO median head is shown as a diamond, as in the lithology section.");
  assert.ok(comparedGlyph.children.some(node=>node.textContent==="Δ=-0.30 m"),"The label shows the LHM - BRO difference.");
  const uncomparedCircle=uncomparedGlyph.children.find(node=>node.attributes?.cy!==undefined);
  assert.equal(uncomparedCircle.attributes.fill,"#cbd5e1",
    "A screen with no LHM layer at its depth gets a grey circle (nothing to compare).");
  assert.ok(uncomparedGlyph.children[0].textContent.includes("no LHM layer"));
  // The section legend floats on the chart, grouped per layer.
  const lhmLegend=sectionLegendLabels();
  const headsAt=lhmLegend.indexOf("Groundwater heads");
  assert.ok(headsAt>=0,"The section legend has a heads group.");
  assert.ok(lhmLegend[headsAt+2].includes("LHM lower")&&lhmLegend[headsAt+4].includes("LHM higher"),
    "Head-difference legend must show low/neutral/high swatches.");
  assert.ok(lhmLegend.includes("LHM flow lines"));
  assert.equal(element("lhm-head-comparison").children[0].children[1].children[0].textContent,"SYNTHETIC / 1");
  // The Section layers panel offers this mode's layers; unticking flow lines removes them.
  assert.deepEqual(sectionLayerKeys(),["heads","streamlines","regisShade","ahn"]);
  toggleSectionLayer("streamlines");
  const afterToggle=element("combined-chart").children[0];
  assert.ok(!afterToggle.children.some(node=>node.attributes?.["data-source"]==="lhm-streamlines"),
    "Unticking LHM flow lines must remove them from the section.");
  assert.ok(!sectionLegendLabels().includes("LHM flow lines"),"The legend follows the ticked layers.");
  toggleSectionLayer("heads");
  assert.ok(!element("combined-chart").children[0].children.some(node=>node.attributes?.["data-source"]==="lhm-head-screens"),
    "Unticking heads removes the screens from the section.");
  assert.equal(element("lhm-head-comparison").children[0].children[1].children[0].textContent,"SYNTHETIC / 1",
    "The head comparison table stays filled.");
  toggleSectionLayer("heads");toggleSectionLayer("streamlines");

  const lhmRequestCountBefore=requests.filter(request=>request.url==="/api/lhm-section").length;
  context.lhmFixture={...context.lhmFixture,requested_year:2078,year:2078,
    layers:[{layer:1,top:[0,0,0],bottom:[-10,-10,-10],head:[2.0,2.0,2.0],head_fresh:[2.0,2.0,2.0],chloride_g_l:[.3,.3,.3]}]};
  element("lhm-year").value="2078";
  const yearChange=element("lhm-year").onchange();
  assert.equal(vm.runInContext("lhmReport",context),null,"Changing the year must clear the stale report immediately.");
  await tick(250);await tick(1000);await yearChange;
  assert.equal(requests.filter(request=>request.url==="/api/lhm-section").length,lhmRequestCountBefore+1,
    "Changing the year must trigger exactly one new LHM request.");
  const lastLhmRequest=requests.filter(request=>request.url==="/api/lhm-section").at(-1);
  assert.equal(JSON.parse(lastLhmRequest.options.body).year,2078);
  assert.equal(element("lhm-status").textContent.includes("LHM 2078 (sea level +0.5 m)"),true);
  assert.equal(element("lhm-year").value,"2078");
  vm.runInContext("autoLoadGeneration++;clearTimeout(autoLoadTimer);",context);

  // Switching back to an already-loaded year reuses it without a request.
  const beforeCachedSwitch=requests.filter(request=>request.url==="/api/lhm-section").length;
  element("lhm-year").value="2020";await element("lhm-year").onchange();
  assert.equal(requests.filter(request=>request.url==="/api/lhm-section").length,beforeCachedSwitch,
    "An already-loaded year must be reused, not re-requested.");
  assert.equal(vm.runInContext("lhmReport.year",context),2020);
  const yearLabel=()=>element("combined-chart").children[0].children
    .find(node=>node.attributes?.["data-source"]==="lhm-year-label")?.textContent;
  assert.equal(yearLabel(),"LHM 2020 | sea level 0 m","The section must show the year and its sea level.");

  // Year movie: loads the missing years one at a time, then steps through all years and loops.
  const base2020=context.lhmFixture;
  context.lhmFixtureForYear=year=>({...base2020,requested_year:year,year,
    sea_level_rise_m:base2020.sea_level_rise_by_year[String(year)],
    layers:[{layer:1,top:[0,0,0],bottom:[-10,-10,-10],head:[year/1000,year/1000,year/1000],
      head_fresh:[year/1000,year/1000,year/1000],chloride_g_l:[.3,.3,.3]}]});
  const movieStart=requests.filter(request=>request.url==="/api/lhm-section").length;
  const playing=element("lhm-play").onclick();
  assert.equal(element("lhm-play").textContent,"Stop movie");
  for(let k=0;k<6;k++)await tick(1000);
  await playing;
  const movieYears=requests.filter(request=>request.url==="/api/lhm-section").slice(movieStart)
    .map(request=>JSON.parse(request.options.body).year);
  assert.deepEqual(movieYears,[2129,2205,2277],"Only the not-yet-loaded years may be requested, in order.");
  assert.equal(yearLabel(),"LHM 2020 | sea level 0 m | movie","The movie starts at the current year.");
  await tick(1500);
  assert.equal(yearLabel(),"LHM 2078 | sea level +0.5 m | movie");
  assert.equal(element("lhm-year").value,"2078","The year selector follows the movie.");
  await tick(1500);await tick(1500);await tick(1500);
  assert.equal(yearLabel(),"LHM 2277 | sea level +3 m | movie");
  await tick(1500);
  assert.equal(yearLabel(),"LHM 2020 | sea level 0 m | movie","The movie loops back to the first year.");
  element("lhm-play").onclick();
  assert.equal(element("lhm-play").textContent,"Play years as movie");
  await tick(1500);
  assert.equal(yearLabel(),"LHM 2020 | sea level 0 m","A stopped movie must not advance.");
  delete context.lhmFixtureForYear;
  // The reload's .finally() queues a follow-on auto-load step (geology/salinity, not set up by
  // this test's fixtures); cancel it the same way other tests in this file do, so it cannot
  // fire during a later, unrelated tick() call.
  vm.runInContext("autoLoadGeneration++;clearTimeout(autoLoadTimer);",context);

  const refreshingLhm=element("refresh-lhm-cache").onclick();
  assert.equal(element("refresh-lhm-cache").disabled,true);
  await flush();await tick(1000);await refreshingLhm;
  assert.ok(requests.some(request=>request.url==="/api/lhm-cache/refresh"));
  assert.equal(vm.runInContext("lhmReport",context),null,"Refreshing the LHM cache must clear the current result.");
  assert.equal(element("lhm-results").hidden,true);
  assert.equal(element("refresh-lhm-cache").disabled,false);
  assert.ok(element("status").textContent.includes("Removed 4"));

  context.salinityFixture={
    ...context.fixture, status:"ok",buffer_m:250, distance:[0,1000],
    summary:["Synthetic salinity summary"],
    uncertainty:{summary:["Synthetic percentile uncertainty"],warnings:["Synthetic percentile caveat"],
      thresholds:[{chloride_g_l:1,all_below_pct:25,straddles_pct:50,all_at_or_above_pct:25}],
      boundary_depths:[{chloride_g_l:1,summary:"Synthetic boundary separation",unresolved_percentile_column_counts:{},
        comparable_length_pct:75,statistics:{p50_elevation_min_m_nap:-80,p50_elevation_max_m_nap:-60,
          spread_length_weighted_median_m:20,spread_min_m:10,spread_max_m:30,
          grid_bracket_span_length_weighted_median_m:40}}]},
    model:{
      status:"ok",source:"Synthetic NHI",warnings:[],layer_top:[0],layer_bottom:[-10],
      p50:[[.1],[12]],p25:[[.05],[8]],p75:[[.15],[16]],
    },
    measurements:{status:"ok",source:"Synthetic observations",warnings:[],records:[
      {id:"ANA_1",location:"Synthetic analysis",typecode:"ANA",kind:"analysis",
        chloride_g_l:.1,value_field:"median_val",distance_m:500,offset_m:20,z_m_nap:-5,
        screen_top_m_nap:-4,screen_bottom_m_nap:-6,count:3,start_time:"1980",end_time:"1990",warnings:[]},
      {id:"BL_1",location:"Synthetic geophysics",typecode:"BL",kind:"geophysics",
        chloride_g_l:12,value_field:"value",distance_m:600,offset_m:30,z_m_nap:-8,
        screen_top_m_nap:null,screen_bottom_m_nap:null,count:null,datetime:"1970",warnings:["No screen"]},
    ]},
  };
  element("mode").value="salinity";
  element("mode").onchange();
  await flush();
  assert.ok(requests.some(request=>request.url==="/api/salinity"),
    "Selecting salinity must load it independently without geological models.");
  await tick(1000);
  assert.equal(element("salinity-results").hidden,false);
  assert.equal(element("download-salinity").disabled,false);
  assert.ok(element("salinity-uncertainty").children.some(node=>node.textContent==="Synthetic percentile uncertainty"));
  assert.equal(element("salinity-uncertainty-table").children[0].children[1].children[2].textContent,"50.0%");
  assert.ok(element("salinity-boundary-depths").children.some(node=>node.textContent==="Synthetic boundary separation"));
  assert.equal(element("salinity-boundary-table").children[0].children[1].children[3].textContent,"20.0");
  assert.equal(vm.runInContext("busy",context),false);
  const salinitySvg=element("combined-chart").children[0];
  const salinityLayer=salinitySvg.children.find(node=>node.attributes?.["data-source"]==="salinity");
  assert.equal(salinityLayer.children.length,2);
  assert.equal(salinityLayer.children[0].attributes.fill,"#3182bd");
  assert.equal(salinityLayer.children[1].attributes.fill,"#bd0026");
  assert.ok(salinityLayer.children[1].children[0].textContent.includes("p25=8.000"));
  const overlay=salinitySvg.children.find(node=>node.attributes?.["data-source"]==="salinity-uncertainty");
  assert.ok(overlay,"Combined salinity view must draw the uncertainty overlay by default.");
  assert.equal(overlay.children.filter(node=>node.attributes?.["data-percentile"]).length,3);
  assert.equal(overlay.children.filter(node=>node.attributes?.["data-uncertainty"]).length,0,
    "Cells entirely below/above the threshold must not be hatched.");
  assert.equal(element("salinity-controls").hidden,false);
  const requestCount=requests.length;
  element("salinity-threshold").value=".15";element("salinity-threshold").onchange();
  const freshOverlay=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="salinity-uncertainty");
  assert.equal(freshOverlay.children.filter(node=>node.attributes?.["data-uncertainty"]==="salinity-range").length,1,
    "p75 exactly at the threshold and p25 below it must hatch the cell.");
  element("salinity-percentile").value="p25";element("salinity-percentile").onchange();
  const p25Svg=element("combined-chart").children[0];
  assert.equal(p25Svg.children.find(node=>node.attributes?.["data-source"]==="salinity").children[1].attributes.fill,"#fd8d3c");
  assert.ok(!p25Svg.children.some(node=>node.attributes?.["data-source"]==="salinity-uncertainty"));
  assert.equal(element("salinity-threshold").disabled,true);
  element("salinity-percentile").value="p75";element("salinity-percentile").onchange();
  const p75Svg=element("combined-chart").children[0];
  assert.equal(p75Svg.children.find(node=>node.attributes?.["data-source"]==="salinity").children[0].attributes.fill,"#41b6c4");
  assert.equal(requests.length,requestCount,"Percentile and threshold controls must reuse already loaded values.");
  element("salinity-percentile").value="combined";element("salinity-percentile").onchange();
  assert.equal(element("salinity-threshold").disabled,false);
  element("salinity-threshold").value="5";element("salinity-threshold").onchange();
  assert.ok(element("combined-status").textContent.includes("5 g/L"));
  const observations=salinitySvg.children.find(node=>node.attributes?.["data-source"]==="salinity-observations");
  const analysis=observations.children[0],geophysics=observations.children[1];
  assert.ok(analysis.children.some(node=>node.attributes?.cy!==undefined),
    "Chemical analyses must use circle symbols.");
  assert.ok(geophysics.children.some(node=>node.attributes?.d),
    "Geophysical estimates must use diamond symbols.");
  assert.ok(analysis.children[0].textContent.includes("1980 to 1990") && analysis.children[0].textContent.includes("n=3"),
    "An analysis with an explicit count/date range must show both as-is.");
  assert.ok(geophysics.children[0].textContent.includes("1970") && !geophysics.children[0].textContent.includes(" to "),
    "A single geophysical measurement must show its one date, not a range with an unknown end.");
  assert.ok(geophysics.children[0].textContent.includes("n=1"),
    "A single geophysical measurement with no explicit count must default to n=1, not unknown.");
  assert.equal(element("salinity-table").children[0].children[2].children[4].textContent,"value / 1");
  assert.equal(element("salinity-table").children[0].children[2].children[5].textContent,"1970");
  assert.ok(!salinitySvg.children.some(node=>node.attributes?.["data-source"]==="heads"),
    "Salinity mode must not obscure chloride with head/geological layers.");
  vm.runInContext("zoomSection(.5);",context);
  assert.equal(vm.runInContext("sectionView.right-sectionView.left",context),500);
  element("mode").value="lithology";element("mode").onchange();
  assert.equal(vm.runInContext("sectionView.right-sectionView.left",context),500,
    "Switching modes must retain the shared section view.");
  assert.equal(element("salinity-controls").hidden,true);

  const panEvent=(x,y,button=2,pointerId=1)=>({
    clientX:x,clientY:y,button,pointerId,preventDefault(){this.defaultPrevented=true;},
  });
  for(const mode of ["lithology","stratigraphy","salinity"]){
    element("mode").value=mode;element("mode").onchange();
    vm.runInContext("sectionView={left:250,right:750,top:5,bottom:-20};renderCombined();",context);
    const panSvg=element("combined-chart").children[0];
    const down=panEvent(585,190);
    panSvg.fire("pointerdown",down);
    assert.equal(down.defaultPrevented,true);
    assert.equal(panSvg.capturedPointer,1);
    assert.equal(panSvg.style.cursor,"grabbing");
    const menu=panEvent(600,200);panSvg.fire("contextmenu",menu);
    assert.equal(menu.defaultPrevented,true,"The context menu must not interrupt right-button panning.");
    panSvg.fire("pointerup",panEvent(688,224));
    const moved=JSON.parse(vm.runInContext("JSON.stringify(sectionView)",context));
    assert.ok(Math.abs(moved.left-200)<1e-8,`${mode}: right drag must pan the actual distance axis.`);
    assert.ok(Math.abs(moved.top-7.5)<1e-8,`${mode}: right drag must pan the actual elevation axis.`);
    assert.equal(panSvg.capturedPointer,null);
    assert.equal(panSvg.style.cursor,"crosshair");
  }
  vm.runInContext("sectionView={left:250,right:750,top:5,bottom:-20};renderCombined();",context);
  const cancelSvg=element("combined-chart").children[0];
  const beforeCancel=vm.runInContext("JSON.stringify(sectionView)",context);
  cancelSvg.fire("pointerdown",panEvent(585,190));
  cancelSvg.fire("pointerup",panEvent(688,224,2,2));
  assert.equal(vm.runInContext("JSON.stringify(sectionView)",context),beforeCancel,"Unrelated pointers cannot complete a drag.");
  cancelSvg.fire("pointercancel",{});
  cancelSvg.fire("pointerup",panEvent(688,224));
  assert.equal(vm.runInContext("JSON.stringify(sectionView)",context),beforeCancel,"Cancelled drags cannot pan.");
  cancelSvg.fire("pointerdown",panEvent(585,190,1));
  cancelSvg.fire("pointerup",panEvent(688,224,1));
  assert.equal(vm.runInContext("JSON.stringify(sectionView)",context),beforeCancel,"Middle-button behavior must stay unchanged.");
  cancelSvg.fire("pointerdown",panEvent(585,190,0));
  cancelSvg.fire("pointerup",panEvent(688,224,0));
  assert.ok(Math.abs(vm.runInContext("sectionView.left",context)-200)<1e-8,"Left-button panning must remain available.");
  vm.runInContext("sectionView={left:0,right:500,top:5,bottom:-20};renderCombined();",context);
  const clampedSvg=element("combined-chart").children[0];
  clampedSvg.fire("pointerdown",panEvent(585,190));
  clampedSvg.fire("pointerup",panEvent(1615,530));
  assert.equal(vm.runInContext("sectionView.left",context),0,"Panning cannot move outside the loaded transect.");

  // REGIS aquitard/complex layers from the loaded geology section must be shaded as a light
  // overlay on top of the salinity and LHM views, without shading aquifers.
  context.regisOverlayFixture={
    status:"ok",
    layers:[
      {code:"NUKRz1",name:"Kreftenheye",hydrogeological_type:"aquifer",top:[0,0,0],bottom:[-10,-10,-10]},
      {code:"NUPZWAk1",name:"Peize-Waalre",hydrogeological_type:"aquitard",top:[-10,-10,-10],bottom:[-20,-20,-20]},
      {code:"NUmv",name:"Maaiveld",hydrogeological_type:"unclassified",top:[0,0,0],bottom:[-5,-5,-5]},
    ],
  };
  vm.runInContext(
    "report={regis:regisOverlayFixture,distance:[0,500,1000],length_m:1000,coordinates_wgs84:lhmFixture.coordinates_wgs84,map_trace:[]};salinityReport=salinityFixture;lhmReport=lhmFixture;",
    context,
  );
  // An (x, z) position must land on exactly the same chart coordinates in every section mode:
  // identical viewBox, plot frame and distance/elevation axis ticks.
  vm.runInContext("report={...report,top:20,bottom:-30,status:'ok'};",context);
  const frameOf=mode=>{
    element("mode").value=mode;element("mode").onchange();
    const chart=element("combined-chart").children[0];
    const ticks=chart.children.filter(node=>node.attributes?.y==="382"||node.attributes?.x==="62")
      .map(node=>[node.attributes.x,node.attributes.y,node.textContent]);
    return JSON.stringify({viewBox:chart.attributes.viewBox,ticks});
  };
  const lithologyFrame=frameOf("lithology");
  assert.ok(JSON.parse(lithologyFrame).ticks.length>=10,"Precondition: axis ticks are found.");
  for(const mode of ["stratigraphy","salinity","lhm"])
    assert.equal(frameOf(mode),lithologyFrame,`The ${mode} section must use exactly the same axes as the lithology section.`);
  const modeControls=html.split('<div class="mode-controls">')[1].split('<div class="controls">')[0];
  assert.ok(modeControls.includes('id="salinity-controls"')&&modeControls.includes('id="lhm-controls"'),
    "Salinity and LHM option rows must share one fixed-height slot so switching modes never moves the chart.");
  assert.ok(html.includes("scrollbar-gutter: stable"),"The page must reserve the scrollbar width so the chart scale never changes.");
  const modeRow=html.split('<div class="controls mode-row">')[1].split('<button id="section-in">')[0];
  assert.ok(modeRow.indexOf('id="mode"')<modeRow.indexOf('class="mode-controls"'),
    "The salinity/LHM options must sit in the same row, to the right of the Colour by dropdown.");
  // Between the controls and the chart there is only the one-line position readout, so the chart
  // never moves; all explanatory text sits below the chart.
  const aboveChart=html.split('<button id="section-reset">')[1].split('<div class="section-layout">')[0];
  assert.ok(aboveChart.includes('id="section-cursor"'),"The location indicator stays directly above the chart.");
  assert.equal((aboveChart.match(/<p[ >]/g)||[]).length,1,"No text other than the location indicator may sit above the chart.");
  assert.match(html,/\.section-cursor \{[^}]*white-space: nowrap[^}]*height: 1\.4em/,"The location indicator must keep a fixed one-line height.");
  const belowChart=html.split('<div class="section-layout">')[1].split('id="salinity-results"')[0];
  for(const text of ["Scroll over the section to zoom","REGIS II, GeoTOP and observed borelogs share","Salinity mode shows NHI chloride","LHM mode shows the LHM4.1-ZZ"])
    assert.ok(belowChart.includes(text),`"${text}" must be below the cross-section.`);
  element("mode").value="salinity";element("mode").onchange();
  const salinityOverlaySvg=element("combined-chart").children[0];
  const salinityAquitardOverlay=salinityOverlaySvg.children.find(node=>node.attributes?.["data-source"]==="regis-aquitard-overlay");
  const salinityUnclassifiedOverlay=salinityOverlaySvg.children.find(node=>node.attributes?.["data-source"]==="regis-unclassified-overlay");
  assert.ok(salinityAquitardOverlay,"REGIS aquitard layers must be shaded over the salinity section.");
  assert.ok(salinityUnclassifiedOverlay,"REGIS complex/unclassified layers must also be shaded over the salinity section.");
  assert.ok(!salinityOverlaySvg.children.some(node=>node.attributes?.["data-source"]==="regis-aquifer-overlay"),
    "REGIS aquifers must not be shaded; only aquitard/complex layers are.");
  assert.equal(salinityAquitardOverlay.children.length,3,"One shaded rect per sampled position for the aquitard layer.");
  assert.equal(salinityAquitardOverlay.attributes["pointer-events"],"none",
    "The shade must not block hovering the underlying chloride cells.");
  assert.ok(sectionLegendLabels().includes("REGIS aquitard (shaded)"),"The salinity legend must list the REGIS aquitard shade.");
  toggleSectionLayer("regisShade");
  assert.ok(!element("combined-chart").children[0].children.some(node=>node.attributes?.["data-source"]==="regis-aquitard-overlay"),
    "Unticking REGIS shading removes it from the salinity section.");
  assert.ok(!sectionLegendLabels().includes("REGIS aquitard (shaded)"));
  toggleSectionLayer("regisShade");

  element("mode").value="lhm";element("mode").onchange();
  const lhmOverlaySvg=element("combined-chart").children[0];
  assert.ok(lhmOverlaySvg.children.some(node=>node.attributes?.["data-source"]==="regis-aquitard-overlay"),
    "REGIS aquitard layers must also be shaded over the LHM section.");
  assert.ok(lhmOverlaySvg.children.some(node=>node.attributes?.["data-source"]==="regis-unclassified-overlay"));
  assert.ok(!lhmOverlaySvg.children.some(node=>node.attributes?.["data-source"]==="regis-aquifer-overlay"));
  vm.runInContext("report=null;sectionView=null;",context);

  context.geotopFixture={
    ...context.fixture,distance:[0,1000],
    regis:{status:"error"},
    geotop:{status:"ok",resolution:[100,100,1],z:[-5],
      lithology:[[6],[2]],stratigraphy:[[4050],[null]],
      lithology_labels:{"6":"sand","2":"clay"},stratigraphy_labels:{"4050":"Synthetic stratigraphic unit"}},
  };
  vm.runInContext("report=geotopFixture;sectionView=null;",context);
  element("mode").value="lithology";element("mode").onchange();
  // Model cells are painted on one canvas image (no per-cell DOM); tooltips are built on demand
  // for the hovered cell by geotopCellText/regisCellText via modelCellTooltip.
  const cellText=(i,j,mode="lithology")=>vm.runInContext(`geotopCellText(${i},${j},"${mode}")`,context);
  const regisText=(k,i)=>vm.runInContext(`regisCellText(report.regis.layers[${k}],${i})`,context);
  const sectionSvg=()=>element("combined-chart").children[0];
  assert.ok(sectionSvg().children.some(node=>node.attributes?.["data-source"]==="model-cells"),
    "REGIS/GeoTOP cells must be drawn as one image layer.");
  assert.ok(!sectionSvg().children.some(node=>["geotop","regis"].includes(node.attributes?.["data-source"])),
    "No per-cell SVG groups may be built for the model cells.");
  // AHN ground level: one path over the model cells, with a gap where AHN has no data.
  vm.runInContext(`ahnProfile={status:"ok",spacing_m:250,resolution_m:5,minimum:-1,maximum:2,
    distance:[0,250,500,750,1000],elevation:[1,2,null,-1,0]};renderCombined();`,context);
  const ahnGroup=sectionSvg().children.find(node=>node.attributes?.["data-source"]==="ahn");
  const ahnPath=ahnGroup?.children.find(node=>node.attributes?.["data-source"]==="ahn-ground-level");
  assert.ok(ahnPath,"The AHN ground level must be drawn in the geology section.");
  assert.equal((ahnPath.attributes.d.match(/M/g)||[]).length,2,"A no-data sample splits the ground-level line.");
  const sectionChildren=sectionSvg().children.map(node=>node.attributes?.["data-source"]);
  assert.ok(sectionChildren.indexOf("model-cells")<sectionChildren.indexOf("ahn")&&
    sectionChildren.indexOf("ahn")<sectionChildren.indexOf("boreholes"),"Ground level lies over the cells, under the symbols.");
  assert.ok(vm.runInContext("ahnStatusText()",context).includes("loaded"));
  assert.ok(sectionLegendLabels().includes("AHN ground level"),"The section legend lists the ground level.");
  assert.deepEqual(sectionLayerKeys(),["boreholes","heads","cover","ahn"],"The geology section offers its own layers.");
  toggleSectionLayer("ahn");
  assert.ok(!sectionSvg().children.find(node=>node.attributes?.["data-source"]==="ahn").children.length,
    "Unticking AHN ground level removes the line.");
  assert.ok(!sectionLegendLabels().includes("AHN ground level"));
  toggleSectionLayer("ahn");
  // Boreholes within the observation distance get a T on the ground level, loaded or not.
  vm.runInContext(`savedBoreReport=boreReport;boreReport={line_valid:true,buffer_m:250,locations:[
      {id:"B1",object_type:"BHR-G",distance_m:250,offset_m:20},{id:"B2",object_type:"BHR-P",distance_m:750,offset_m:200},
      {id:"B3",object_type:"BHR-G",distance_m:500,offset_m:400}],
    boreholes:[{id:"B1",object_type:"BHR-G",distance_m:250,offset_m:20,nap_projectable:true,reference_elevation_m:1.5,
      intervals:[{top_nap_m:1.5,bottom_nap_m:-3,lithology:"zand"}]}]};renderCombined();`,context);
  const markers=JSON.parse(vm.runInContext("JSON.stringify(boreholeMarkers().map(m=>[m.id,m.surface,m.state]))",context));
  assert.deepEqual(markers.map(([id,surface])=>[id,surface]),[["B1",1.5],["B2",-1]],
    "A loaded NAP log stands on its own surface; an unloaded one on the AHN ground level; one beyond the distance has none.");
  assert.ok(markers[1][2].includes("not loaded"));
  const tees=sectionSvg().children.find(node=>node.attributes?.["data-source"]==="boreholes").children
    .filter(node=>node.attributes?.["data-borehole-marker"]);
  assert.equal(tees.length,2,"Each borehole within the distance is marked with a T.");
  assert.ok(element("combined-status").textContent.includes("2 boreholes within 250 m"));
  toggleSectionLayer("boreholes");
  assert.ok(!sectionSvg().children.find(node=>node.attributes?.["data-source"]==="boreholes").children.length,
    "Unticking borelogs also hides the T markers.");
  toggleSectionLayer("boreholes");
  vm.runInContext("boreReport=savedBoreReport;",context);
  vm.runInContext("ahnProfile=null;renderCombined();",context);
  assert.ok(cellText(0,0).includes("6: sand"));
  assert.ok(cellText(0,0).includes("stratigraphic unit 4050: Synthetic stratigraphic unit"));
  assert.ok(cellText(1,0).includes("stratigraphic unit unavailable"));
  context.geotopFixture.geotop.stratigraphy[1][0]=9999;
  element("mode").onchange();
  assert.ok(cellText(1,0).includes("stratigraphic unit 9999: untranslated"));
  element("mode").value="stratigraphy";element("mode").onchange();
  assert.ok(cellText(0,0,"stratigraphy").includes("4050: Synthetic stratigraphic unit"));
  Object.assign(context.geotopFixture.geotop,{
    rows:[],summary:[],variables:[],available_variables:[],warnings:[],
  });
  context.geotopFixture.deposition={
    status:"ok",source:"TNO - DINOloket, Boven-Noordzee Groep.",retrieved_at:"2026-11-12T00:00:00Z",
    limitations:"Regional context, not local dating.",
    units:[{name:"Eem Formation",model_units:["GeoTOP 4110","REGIS EEz1"],
      age:"Eemien. (approximately 130 ka BP to 115 ka BP)",environment:"Shallow marine.",
      url:"https://www.dinoloket.nl/stratigrafische-nomenclator/eem-formatie",previous_names:null}],
  };
  vm.runInContext("renderReport();",context);
  const discussion=element("interpretation").children.map(node=>node.textContent);
  assert.ok(discussion.includes("Depositional age and environment"));
  assert.ok(discussion.some(value=>value?.includes("130 ka BP to 115 ka BP")&&value.includes("Shallow marine")));
  const sourceLine=element("interpretation").children.find(node=>node.children?.some(child=>child.href));
  assert.equal(sourceLine.children[0].href,"https://www.dinoloket.nl/stratigrafische-nomenclator/eem-formatie");
  assert.ok(discussion.some(value=>value?.includes("Retrieved 2026-11-12T00:00:00Z")));
  assert.ok(discussion.includes("Regional context, not local dating."));
  context.geotopFixture.deposition={status:"unavailable",units:[],message:"Use Load stratigraphic reference to fetch DINOloket data."};
  vm.runInContext("renderReport();",context);
  assert.ok(element("interpretation").children.some(node=>node.textContent==="Use Load stratigraphic reference to fetch DINOloket data."));
  delete context.geotopFixture.deposition;
  vm.runInContext("renderReport();",context);
  assert.ok(!element("interpretation").children.some(node=>node.textContent==="Depositional age and environment"),
    "Older reports without depositional context must still render normally.");
  context.geotopFixture.regis={
    status:"ok",layers:[{
      code:"NUKRz1",name:"Kreftenheye Formation",hydrogeological_type:"aquifer",
      top:[-5,-8],bottom:[-15,-20],
      estimates:{
        transmissivity:{selected_window:{units:"m2/day",samples:[450.5,null]}},
        resistance:{selected_window:{units:"days",samples:[null,37.25]}},
      },
    },{
      code:"NUmv",name:"Maaiveld",hydrogeological_type:"unclassified",
      top:[-2,-2],bottom:[-20,-20],estimates:{},
    }],
  };
  vm.runInContext("report=geotopFixture;sectionView=null;",context);
  element("mode").value="lithology";element("mode").onchange();
  assert.ok(regisText(0,0).includes("T (kh*thickness, window) = 451 m2/day"));
  assert.ok(regisText(0,1).includes("c (thickness/kv, window) = 37.3 days"));
  assert.ok(!regisText(0,0).includes("c (thickness/kv"),
    "A missing sample at this position must not show the other layer's value.");
  assert.ok(!regisText(0,1).includes("T (kh*thickness"));
  assert.ok(regisText(1,0).includes("Transmissivity/resistance not calculated at this position"),
    "The main REGIS tooltip must still describe unclassified units, even without T/c.");
  const [withRegisTooltip,withoutRegisTooltip]=[cellText(0,0),cellText(1,0)];
  assert.ok(withRegisTooltip.includes("\nREGIS NUKRz1 (Kreftenheye Formation, aquifer)"),"REGIS info must start on a new line.");
  assert.ok(withRegisTooltip.includes("T (kh*thickness, window) = 451 m2/day"));
  assert.ok(!withRegisTooltip.includes("NUmv"),
    "An overlapping REGIS unit without a calculable transmissivity/resistance (e.g. maaiveld) must be excluded.");
  assert.ok(withoutRegisTooltip.includes("\nNo REGIS transmissivity/resistance resolved at this position/elevation."),
    "A GeoTOP voxel outside every REGIS layer's calculable elevation range must not guess an underlying unit.");
  context.geotopFixture.regis.layers[0].estimates={};
  element("mode").onchange();
  assert.ok(regisText(0,0).includes("Transmissivity/resistance not calculated at this position"));

  // Hover lookup: the topmost painted cell under the pointer - a GeoTOP voxel where one exists,
  // otherwise the last-drawn REGIS layer containing that elevation; nothing outside all cells.
  const tooltipAt=(distance,elevation)=>vm.runInContext(`modelCellTooltip(${distance},${elevation},"lithology")`,context);
  assert.ok(tooltipAt(100,-5).startsWith("GeoTOP 6: sand"));
  assert.ok(tooltipAt(900,-5).startsWith("GeoTOP 2: clay"),"The second sample's cell must be found past the midpoint.");
  assert.ok(tooltipAt(100,-10).startsWith("REGIS NUmv"),"Below the voxel, the topmost REGIS layer must be reported.");
  assert.equal(tooltipAt(100,-25),"","No tooltip where no cell is painted.");
  const svgNode=sectionSvg();
  svgNode.fire("pointermove",{clientX:70+100/1000*1030,clientY:20+(20-(-5))/(20-(-30))*340,target:svgNode});
  assert.equal(element("section-tooltip").hidden,false,"Hovering a painted cell must show its tooltip.");
  assert.ok(element("section-tooltip").textContent.startsWith("GeoTOP 6: sand"));
  svgNode.fire("pointerleave",{});
  assert.equal(element("section-tooltip").hidden,true);

  context.geotopFixture.geotop.cover_resistance={resistance:{units:"days",samples:[452,null]}};
  element("mode").onchange();
  const [withCoverTooltip,withoutCoverTooltip]=[cellText(0,0),cellText(1,0)];
  assert.ok(withCoverTooltip.includes("\nHolocene cover resistance (this position) = 452 d"));
  assert.ok(withoutCoverTooltip.includes("\nHolocene cover resistance (this position) = unavailable (incomplete Holocene kv coverage)"));
  const coverStrip=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="cover-resistance-profile");
  assert.equal(coverStrip.children.length,2,"One resistance profile bar per section position.");
  assert.ok(coverStrip.children[0].children[0].textContent.includes("452 d"));
  assert.ok(coverStrip.children[1].children[0].textContent.includes("unavailable (incomplete Holocene kv coverage)"));

  // Hovering the resistance strip above the plot moves the guide line and both map crosshairs.
  context.geotopFixture.map_trace=[
    {distance_m:0,latitude:52.26,longitude:4.46},{distance_m:1000,latitude:52.26,longitude:4.48},
  ];
  element("mode").onchange();
  const stripSvg=sectionSvg();
  stripSvg.fire("pointermove",{clientX:70+250/1000*1030,clientY:10,target:stripSvg});
  assert.equal(element("section-cursor").textContent,"0.250 km from A",
    "Over the resistance strip the cursor follows the position, without an elevation.");
  assert.equal(element("section-tooltip").hidden,true,"The strip keeps its own title; no cell tooltip.");
  const guideLine=stripSvg.children.find(node=>node.attributes?.stroke==="#bf164f");
  assert.equal(guideLine.attributes.visibility,"visible","The vertical guide line must follow the strip hover.");
  const pointerAt=vm.runInContext("[sectionPointer.location,miniPointer.location]",context);
  for(const location of pointerAt){
    assert.equal(location[0],52.26);assert.ok(Math.abs(location[1]-4.465)<1e-9,
      "Both map crosshairs must sit at the hovered strip position.");
  }

  // Section zoom is mirrored on the profile map, and zooming/panning the profile map sets the
  // section's horizontal extent.
  vm.runInContext("zoomSection(.5,.25,.5);",context);
  const fitted=vm.runInContext("miniMap.fitted.points",context);
  assert.ok(Math.abs(fitted[0][1]-4.4625)<1e-9&&Math.abs(fitted.at(-1)[1]-4.4725)<1e-9,
    "Zooming the section must fit the profile map to the visible part of the line.");
  assert.deepEqual(JSON.parse(vm.runInContext("JSON.stringify([sectionView.left,sectionView.right])",context)),[125,625],
    "Fitting the profile map must not feed back into the section zoom.");
  vm.runInContext(`miniMap.getBounds=()=>({getWest:()=>4.468,getEast:()=>4.4741,getSouth:()=>52.2,getNorth:()=>52.3});
    miniMap.fire("moveend",{});`,context);
  const [left,right]=JSON.parse(vm.runInContext("JSON.stringify([sectionView.left,sectionView.right])",context));
  assert.ok(Math.abs(left-397.5)<3&&Math.abs(right-707.5)<3,
    `Zooming the profile map must set the section to the line inside the map (got ${left}-${right}).`);
  const fittedAgain=vm.runInContext("miniMap.fitted",context);
  assert.equal(fittedAgain.points,fitted,"A section change made from the map must not refit the map.");
  vm.runInContext(`miniMap.getBounds=()=>({getWest:()=>4.4,getEast:()=>4.6,getSouth:()=>52.2,getNorth:()=>52.3});
    miniMap.fire("moveend",{});`,context);
  assert.deepEqual(JSON.parse(vm.runInContext("JSON.stringify(sectionView)",context)),{left:0,right:1000,bottom:-17.5,top:7.5},
    "Zooming the map out over the whole line shows the whole line, keeping the section's elevation window.");
  delete context.geotopFixture.map_trace;
  context.geotopFixture.map_trace=[];
  delete context.geotopFixture.geotop.cover_resistance;
  element("mode").onchange();
  assert.ok(!cellText(0,0).includes("Holocene cover resistance"),
    "Older reports without cover_resistance must still render normally.");
  assert.ok(!element("combined-chart").children[0].children.some(node=>node.attributes?.["data-source"]==="cover-resistance-profile"),
    "No resistance profile strip is drawn when cover_resistance is absent.");
  vm.runInContext("report=null;",context);

  context.boundaryFixture={
    layer_top:[0,-10],layer_bottom:[-10,-30],
    p25:[[.1,.5],[.5,2]],p50:[[.5,2],[2,3]],p75:[[2,3],[3,4]],
  };
  const boundaries=key=>JSON.parse(vm.runInContext(
    `JSON.stringify(salinityBoundarySegments(boundaryFixture,[0,100],100,"${key}",1))`,context));
  assert.deepEqual(boundaries("p25"),[[50,-30,50,-10],[50,-10,100,-10]]);
  assert.deepEqual(boundaries("p50"),[[50,-10,50,0],[0,-10,50,-10]]);
  assert.deepEqual(boundaries("p75"),[],
    "No boundary against the domain edge when the entire percentile is above threshold.");
  context.boundaryFixture.p25[0][1]=null;
  assert.deepEqual(boundaries("p25"),[[50,-10,100,-10]]);
  assert.deepEqual(boundaries("p50"),[[50,-10,50,0]],
    "Boundaries must not bridge missing percentile triplets.");
  context.boundaryFixture.p25[0][1]=3;
  assert.deepEqual(boundaries("p50"),[[50,-10,50,0]],
    "Crossed percentile triplets must not create spurious boundaries.");
  context.boundaryFixture.p25[0][1]=.5;
  context.boundaryFixture.layer_top[1]=-11;
  assert.deepEqual(boundaries("p50"),[[50,-10,50,0]],
    "Vertical gaps between source layers must not be bridged.");

  context.salinityFixture.model.p25[0][0]=.2; // Crossed source percentiles must stay visible as a diagnostic.
  context.salinityFixture.model.p75[1][0]=null;
  element("mode").value="salinity";element("mode").onchange();
  const invalidOverlay=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="salinity-uncertainty");
  assert.ok(invalidOverlay.children.some(node=>node.attributes?.["data-uncertainty"]==="salinity-crossed"));
  assert.ok(invalidOverlay.children.some(node=>node.attributes?.["data-uncertainty"]==="salinity-incomplete"));
  assert.ok(invalidOverlay.children.filter(node=>node.attributes?.["data-percentile"]).every(group=>group.children.length===0));
  element("bottom").onchange();
  assert.equal(vm.runInContext("salinityReport",context),null,
    "Elevation changes must invalidate the sampled chloride layers.");
  assert.equal(element("download-salinity").disabled,true);
  const pending=vm.runInContext('requestData("/api/error",{})',context);
  const rejected=assert.rejects(pending,/Synthetic query failure/);
  await flush();await tick(1000);await rejected;
  const refreshing=element("refresh-head-cache").onclick();
  assert.equal(element("refresh-head-cache").disabled,true);
  await flush();await tick(1000);await refreshing;
  assert.equal(vm.runInContext("headReport",context),null);
  assert.equal(vm.runInContext("headLocations",context),null);
  assert.equal(vm.runInContext("headLocationBoundsKey",context),"");
  assert.equal(vm.runInContext("headMarkers.layers.size",context),0);
  assert.equal(element("refresh-head-cache").disabled,false);
  assert.ok(element("status").textContent.includes("Removed 12"));
  assert.ok(requests.some(request=>request.url==="/api/head-cache/refresh"));
  vm.runInContext("report={};boreReport={boreholes:[{id:'cached-bore'}]};headReport=fixture;",context);
  const refreshingGeology=element("refresh-geology-cache").onclick();
  assert.equal(element("refresh-geology-cache").disabled,true);
  await flush();await tick(1000);await refreshingGeology;
  assert.equal(vm.runInContext("report",context),null);
  assert.equal(vm.runInContext("boreReport",context),null);
  assert.equal(vm.runInContext("headReport",context),context.fixture,
    "Refreshing boreholes/geology must not clear unrelated groundwater heads.");
  assert.equal(vm.runInContext("boreMarkers.layers.size",context),0);
  assert.equal(element("refresh-geology-cache").disabled,false);
  assert.ok(element("status").textContent.includes("Removed 7"));
  assert.equal(element("results").hidden,true);
  assert.equal(element("bore-results").hidden,true);
  const nomenclatorLoad=element("load-nomenclator").onclick();
  assert.equal(element("load-nomenclator").disabled,true);
  await flush();await tick(1000);await nomenclatorLoad;
  assert.equal(element("load-nomenclator").disabled,false);
  assert.ok(element("nomenclator-status").textContent.includes("Loaded 41 DINOloket formations"));
  assert.equal(element("nomenclator-status").className,"muted");
  assert.ok(requests.some(request=>request.url==="/api/nomenclator/refresh"));
  nomenclatorError=true;
  const nomenclatorFailure=element("load-nomenclator").onclick();
  await flush();await tick(1000);await nomenclatorFailure;
  assert.ok(element("nomenclator-status").textContent.includes("Synthetic DINOloket failure"));
  assert.equal(element("nomenclator-status").className,"error");
  nomenclatorError=false;

  // Progressive background auto-loading: once a line exists, geology, salinity and LHM start
  // together; then borehole logs within the buffer and head measurements load one at a time,
  // all without any button press, resuming automatically as each step completes.
  // Invalidate any auto-load continuation already pending from earlier in this test (it would
  // otherwise run prematurely, before the fixtures below exist) and drain any stale
  // location-search timer left by earlier cache-refresh tests, so neither fires during this test.
  vm.runInContext("autoLoadGeneration++;clearTimeout(autoLoadTimer);",context);
  await tick(250);await tick(1000);await tick(250);await tick(1000);
  context.sectionFixture={
    status:"ok",created:"2026-11-12",length_m:1000,top:20,bottom:-30,distance:[0,500,1000],
    observations:"Synthetic observations.",
    coordinates_wgs84:[[4.46,52.26],[4.48,52.26]],map_trace:[],
    geotop:{status:"ok",model:"GeoTOP synthetic",source:"Synthetic GeoTOP",resolution:[100,100,.5],
      variables:["lithology"],available_variables:["lithology"],warnings:[],summary:[],rows:[],
      lithology:[],lithology_labels:{},stratigraphy:[],stratigraphy_labels:{},z:[0,-30]},
    regis:{status:"ok",model:"REGIS synthetic",source:"Synthetic REGIS",resolution:[100,100],
      variables:["kh"],available_variables:["kh"],warnings:[],summary:[],layers:[],hydraulic_coverage:{}},
  };
  context.autoBoreReport={
    status:"ok",source:"Synthetic",created:"2026-11-12",crs:"EPSG:28992",bbox:[92000,474000,94000,476000],
    buffer_m:250,sources:[],warnings:[],failures:[],searched_wells:1,line_valid:true,
    coordinates_wgs84:[[4.46,52.26],[4.48,52.26]],coordinates_rd:[[93000,475000],[93200,475100]],
    locations:[{
      id:"AUTO_BORE",object_type:"BHR-P",offset_m:10,distance_m:500,latitude:52.26,longitude:4.47,
      x_rd:93000,y_rd:475000,retrieved_at:null,from_cache:false,under_review:false,
    }],
    boreholes:[],
  };
  context.boreholeApiFixture={borehole:{
    id:"AUTO_BORE",object_type:"BHR-P",distance_m:500,offset_m:10,x_rd:93000,y_rd:475000,
    retrieved_at:null,from_cache:false,under_review:false,reference_elevation_m:null,vertical_datum:null,
    warnings:[],intervals:[],
  }};
  vm.runInContext(`
    report=null;salinityReport=null;lhmReport=null;headReport=null;boreReport=autoBoreReport;
    geologyFailed=false;salinityFailed=false;lhmFailed=false;headsFailed=false;
    boreholeAutoFailedIds.clear();autoLoadGeneration++;queueAutoLoad();
  `,context);
  const baseline=requests.length;
  const pipelineUrls=()=>requests.slice(baseline).map(request=>request.url)
    .filter(url=>["/api/section","/api/salinity","/api/lhm-section","/api/borehole","/api/heads"].includes(url));
  await tick(250);
  assert.deepEqual(pipelineUrls().slice().sort(),["/api/heads","/api/lhm-section","/api/salinity","/api/section"],
    "Heads, geology, salinity and LHM must all start together first, before borehole logs.");
  assert.equal(element("load-heads").disabled,false,
    "Load buttons must stay clickable while a background resource is loading, to jump the queue.");
  assert.equal(element("load-salinity").disabled,false);
  assert.equal(element("load-lhm").disabled,false);
  assert.equal(element("analyze").disabled,false);
  assert.equal(element("undo").disabled,false,
    "The line must stay editable while background loading is in progress.");
  assert.equal(element("top").disabled,false);
  // Pressing Load LHM model while the background request is already in flight must reuse it,
  // not issue a second lhm-section request.
  const jumpedLhmClick=element("load-lhm").onclick();
  await flush();
  assert.equal(pipelineUrls().filter(url=>url==="/api/lhm-section").length,1,
    "Clicking Load LHM model during the background load must not duplicate the request.");
  await tick(1000);await jumpedLhmClick;
  assert.equal(vm.runInContext("report",context),context.sectionFixture,"Geology must load without a button press.");
  assert.equal(vm.runInContext("salinityReport",context),context.salinityFixture);
  assert.equal(vm.runInContext("lhmReport",context),context.lhmFixture);
  await tick(250);
  const modelUrls=pipelineUrls().slice(0,4).sort();
  assert.deepEqual(modelUrls,["/api/heads","/api/lhm-section","/api/salinity","/api/section"]);
  assert.deepEqual(pipelineUrls().slice(4),["/api/borehole"],
    "Borehole lithology within the line buffer follows the models, without re-requesting anything already loaded.");
  await tick(1000);
  assert.equal(vm.runInContext("boreReport.boreholes.length",context),1);
  assert.equal(vm.runInContext("boreReport.boreholes[0].id",context),"AUTO_BORE");
  await tick(250);
  assert.deepEqual(pipelineUrls().slice(4),["/api/borehole"],"Heads must not be requested twice.");
  await tick(1000);
  assert.equal(vm.runInContext("headReport",context),context.fixture);
  const pipelineRequestCount=pipelineUrls().length;
  await tick(250);await tick(1000);
  assert.equal(pipelineUrls().length,pipelineRequestCount,
    "Once every resource is loaded, the background pipeline must stay idle and not repeat requests.");

  // While drawing, clicks always add vertices, even when the section for the current vertices
  // has already loaded (a fast cached load between clicks used to reset a multi-point line).
  // A double-click finishes the line; the next click then starts a new one.
  const line=()=>JSON.parse(vm.runInContext("JSON.stringify(coordinates)",context));
  assert.equal(vm.runInContext("coordinates.length",context),2,
    "Precondition: a two-point line is already drawn and loaded.");
  vm.runInContext("lineFinished=false;",context);
  assert.ok(vm.runInContext("sectionData()",context),"Precondition: section data for the line is loaded.");
  vm.runInContext('map.fire("click",{latlng:{lat:52.30,lng:4.50}});',context);
  assert.equal(line().length,3,"A click while still drawing must add a vertex, even though the section has loaded.");
  // The two clicks of a double-click land on the same spot: one vertex, then the line is finished.
  vm.runInContext('map.fire("click",{latlng:{lat:52.30,lng:4.50}});map.fire("dblclick",{latlng:{lat:52.30,lng:4.50}});',context);
  assert.equal(line().length,3,"A double-click must not add a duplicate vertex.");
  assert.ok(element("line-info").textContent.includes("finished"),"The line info must say the line is finished.");
  vm.runInContext("report=sectionFixture;",context);
  const finishedLine=line();
  vm.runInContext('map.fire("click",{latlng:{lat:52.31,lng:4.51}});',context);
  assert.deepEqual(line(),finishedLine,"A click on the map must not change or discard a finished line.");
  assert.equal(vm.runInContext("report",context),context.sectionFixture,"Its cross-section stays loaded.");
  assert.ok(element("line-info").textContent.includes("Clear line"),"The line info explains how to start over.");
  // Only Clear line starts over; the next clicks then draw a new line.
  element("clear").onclick();
  vm.runInContext('map.fire("click",{latlng:{lat:52.31,lng:4.51}});map.fire("click",{latlng:{lat:52.20,lng:4.40}});',context);
  assert.deepEqual(line(),[[52.31,4.51],[52.20,4.40]],"After Clear line, clicks draw a new line.");
  assert.equal(vm.runInContext("report",context),null,"Starting a new line discards the previous section.");
  assert.ok(element("line-info").textContent.includes("double-click to finish"));
  // Undo reopens a finished line for editing.
  vm.runInContext('map.fire("dblclick",{});',context);element("undo").onclick();
  vm.runInContext('map.fire("click",{latlng:{lat:52.25,lng:4.45}});',context);
  assert.equal(line().length,2,"After Undo, clicks add points again.");
  // While drawing, a vertex can be picked up and moved; the click ending the drag adds nothing.
  assert.equal(element("map").dataset.drawing,"true");
  vm.runInContext('startVertexDrag(0,{originalEvent:{button:0}});map.fire("mousemove",{latlng:{lat:52.22,lng:4.42}});'
    +'map.fire("mousemove",{latlng:{lat:52.23,lng:4.43}});map.fire("mouseup",{});map.fire("click",{latlng:{lat:52.23,lng:4.43}});',context);
  assert.deepEqual(line(),[[52.23,4.43],[52.25,4.45]],"Dragging a vertex moves it, without adding one at the drop point.");
  assert.equal(vm.runInContext("vertexDrag",context),null);
  // A press without movement is no drag; a finished line's vertices cannot be moved.
  vm.runInContext('startVertexDrag(1,{});map.fire("mouseup",{});',context);
  assert.deepEqual(line(),[[52.23,4.43],[52.25,4.45]]);
  vm.runInContext('map.fire("dblclick",{});startVertexDrag(0,{});map.fire("mousemove",{latlng:{lat:52.0,lng:4.0}});map.fire("mouseup",{});',context);
  assert.deepEqual(line(),[[52.23,4.43],[52.25,4.45]],"A finished line's vertices are fixed.");
  assert.equal(element("map").dataset.drawing,"false");
  element("undo").onclick();element("clear").onclick();
  vm.runInContext('map.fire("click",{latlng:{lat:52.31,lng:4.51}});map.fire("click",{latlng:{lat:52.25,lng:4.45}});',context);

  // A heads download for a superseded line must not block the new line: the page cancels the
  // old server job and immediately requests heads for the current line.
  complete=false;
  const headsBaseline=requests.length;
  vm.runInContext("headReport=null;headsFailed=false;loadHeadsOnce().catch(()=>{});",context);
  await flush();
  const staleHeads=requests.slice(headsBaseline).filter(request=>request.url==="/api/heads");
  assert.equal(staleHeads.length,1);
  const staleJob=[...jobs.entries()].filter(([,url])=>url==="/api/heads").at(-1)[0];
  vm.runInContext("autoLoadGeneration++;loadHeadsOnce().catch(()=>{});",context);
  await flush();
  assert.equal(requests.slice(headsBaseline).filter(request=>request.url==="/api/heads").length,2,
    "A new line must request its heads at once, not wait for the superseded request to finish.");
  await tick(1000);
  assert.ok(requests.some(request=>request.url===`/api/jobs/${staleJob}`&&request.options?.method==="DELETE"),
    "The superseded heads job must be cancelled on the server so it frees its worker.");
  complete=true;await tick(1000);

  // Sources switched off in config.toml are neither requested nor offered.
  vm.runInContext(`SOURCES.salinity=false;SOURCES.lhm=false;
    coordinates=[[52.26,4.46],[52.26,4.48]];lineFinished=true;
    report=null;salinityReport=null;lhmReport=null;geologyFailed=false;salinityFailed=false;lhmFailed=false;
    autoLoadGeneration++;queueAutoLoad();`,context);
  const switchBaseline=requests.length;
  await tick(250);
  const switched=requests.slice(switchBaseline).map(request=>request.url);
  assert.ok(switched.includes("/api/section"),"Enabled sources still load.");
  assert.ok(!switched.includes("/api/salinity")&&!switched.includes("/api/lhm-section"),
    "Switched-off sources must not be requested.");
  vm.runInContext("applySourceSwitches();",context);
  assert.equal(element("load-lhm").hidden,true,"Load buttons of switched-off sources are hidden.");
  assert.equal(element("load-salinity").hidden,true);
  vm.runInContext("SOURCES.salinity=true;SOURCES.lhm=true;",context);
  complete=true;await tick(1000);

  console.log("Viewer checks passed: map-first/background loading, opt-in salinity sites/grouping/retries/stale suppression, percentile overlays/boundaries/hatching/nodata/shared zoom, explicit errors.");
}

main().catch(error=>{console.error(error);process.exitCode=1;});
