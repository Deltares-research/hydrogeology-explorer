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
  bindTooltip() { return this; }
  bindPopup(popup) { this.popup=popup; return this; }
  getBounds() { return {pad() { return this; }}; }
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
  element("lhm-streamlines").checked = true;
  const timers = new Map(), requests = [], jobs = new Map();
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
      canvas:()=>({}),
      map() {
        mapCount++;
        return {
          layers:new Set(), handlers:{}, setView(){return this;},
          on(event,callback){(this.handlers[event]||=[]).push(callback);return this;},
          fire(event,payload){for(const callback of this.handlers[event]||[])callback(payload);},
          getCenter:()=>({lat:52.26,lng:4.47}), getZoom:()=>13,
          getBounds:()=>({getWest:()=>mapBounds.west,getEast:()=>mapBounds.east,getSouth:()=>mapBounds.south,getNorth:()=>mapBounds.north}),
          invalidateSize(){}, fitBounds(){}, hasLayer(layer){return this.layers.has(layer);},
          removeLayer(layer){this.layers.delete(layer);},
        };
      },
      tileLayer:()=>new Layer(), polyline:()=>new Layer(), layerGroup:()=>new Layer(),
      circleMarker:()=>new Layer(), marker:()=>new Layer(), divIcon:()=>({}),
      control:{layers:()=>new Layer()},
    },
    async fetch(url, options) {
      assert.ok(mapCount>0, "The map must be created before any API request.");
      requests.push({url,options});
      if (options?.method==="POST") {
        assert.equal(options.headers.Prefer,"respond-async");
        const id=(jobs.size+1).toString(16).padStart(32,"0");
        jobs.set(id,url);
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
      if (endpoint==="/api/lhm-section") return {ok:true,status:200,json:async()=>context.lhmFixture};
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
  const mapLegend=html.split('aria-label="Observation map legend"')[1].split("</div>")[0];
  for(const label of ["Salinity analysis site (ANA)","Salinity geophysical site","Salinity analysis + geophysics"])
    assert.ok(mapLegend.includes(label),"Salinity symbols must appear in the visible legend directly below the map.");
  const script=html.split("<script>")[1].split("</script>")[0];
  new vm.Script(script).runInContext(context);
  const flush=async()=>{for(let i=0;i<30;i++)await Promise.resolve();};
  const tick=async delay=>{
    for(const [id,timer] of [...timers])if(timer.delay===delay){timers.delete(id);timer.callback();}
    await flush();
  };
  assert.equal(mapCount,1);
  for(const layer of ["boreMarkers","headMarkers","salinityMarkers"])
    assert.equal(vm.runInContext(`map.hasLayer(${layer})`,context),false,
      `${layer} must start unchecked; the map opens with all data-type layers off.`);
  assert.equal(requests.length,0,"Map initialization must not wait for /api/config.");
  assert.equal(element("example").disabled,false);
  await tick(250);
  assert.deepEqual(requests.map(request=>request.url).sort(),["/api/head-locations","/api/locations"]);
  assert.equal(vm.runInContext("locationsLoading",context),true);
  vm.runInContext("coordinates=[[52.26,4.46],[52.26,4.48]];syncControls();",context);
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
    }],
  };
  vm.runInContext("headReport=fixture;renderHeads();",context);
  vm.runInContext("headLocations={...fixture,locations:fixture.filters,failures:[],warnings:[]};renderHeadLocations();",context);
  const headMarker=vm.runInContext("[...headMarkers.layers][0]",context);
  assert.equal(typeof headMarker.popup,"function","Head popup DOM must be deferred until the marker opens.");
  assert.ok(headMarker.popup().children.some(node=>node.textContent?.includes("Median head: 1.50")));
  assert.equal(element("head-results").hidden,false);
  assert.equal(element("combined-results").hidden,false);
  const svg=element("combined-chart").children[0];
  const headLayer=svg.children.find(node=>node.attributes?.["data-source"]==="heads");
  const glyph=headLayer.children[0];
  const circle=glyph.children.find(node=>node.attributes?.cy!==undefined);
  assert.equal(Number(circle.attributes.cy),196.8,"Median label must be anchored at the screen midpoint.");
  const diamond=glyph.children.find(node=>node.attributes?.d);
  assert.ok(diamond.attributes.d.startsWith("M585 140.8"),"Head diamond must use head elevation, not screen elevation.");
  assert.ok(glyph.children.some(node=>node.textContent==="h=1.50 m"));

  context.lhmFixture={
    status:"ok",source:"C:\\data\\NHIzoetzout\\LHMzz",timestamp:"20200101000000",
    retrieved_at:"2026-11-12T00:00:00Z",from_cache:false,
    coordinates_wgs84:context.fixture.coordinates_wgs84,map_trace:[],length_m:1000,top:20,bottom:-30,
    distance:[0,500,1000],
    layers:[
      {layer:1,top:[0,0,0],bottom:[-10,-10,-10],head:[1.0,1.2,1.1],head_fresh:[1.0,1.2,1.1],chloride_g_l:[.1,.1,.1]},
      {layer:2,top:[-10,-10,-10],bottom:[-20,-20,-20],head:[.5,.6,null],head_fresh:[.5,.6,null],chloride_g_l:[5,5,null]},
    ],
    streamlines:[[[0,-5],[500,-8],[1000,-12]]],
    warnings:["LHM results are shown for 2020 only; other sea-level scenarios/timesteps are not available here."],
  };
  element("mode").value="lhm";element("mode").onchange();
  await tick(250);await tick(1000);
  assert.ok(requests.some(request=>request.url==="/api/lhm-section"),"Switching to LHM mode must auto-load it once.");
  assert.equal(element("lhm-results").hidden,false);
  assert.equal(element("download-lhm").disabled,false);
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
  const comparisonGroup=lhmSvg.children.find(node=>node.attributes?.["data-source"]==="lhm-head-comparison");
  assert.equal(comparisonGroup.children.length,1,"One BRO filter falls within the loaded LHM section.");
  assert.ok(comparisonGroup.children[0].children[0].textContent.includes("BRO median head 1.50")
    &&comparisonGroup.children[0].children[0].textContent.includes("LHM layer 1 head 1.20"));
  assert.equal(element("lhm-head-comparison").children[0].children[1].children[0].textContent,"SYNTHETIC / 1");
  element("lhm-streamlines").checked=false;element("lhm-streamlines").onchange();
  const afterToggle=element("combined-chart").children[0];
  assert.ok(!afterToggle.children.some(node=>node.attributes?.["data-source"]==="lhm-streamlines"),
    "Unchecking Show streamlines must remove them from the section.");
  element("lhm-streamlines").checked=true;element("lhm-streamlines").onchange();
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

  context.geotopFixture={
    ...context.fixture,distance:[0,1000],
    regis:{status:"error"},
    geotop:{status:"ok",resolution:[100,100,1],z:[-5],
      lithology:[[6],[2]],stratigraphy:[[4050],[null]],
      lithology_labels:{"6":"sand","2":"clay"},stratigraphy_labels:{"4050":"Synthetic stratigraphic unit"}},
  };
  vm.runInContext("report=geotopFixture;sectionView=null;",context);
  element("mode").value="lithology";element("mode").onchange();
  const geotopLayer=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="geotop");
  assert.ok(geotopLayer.children[0].children[0].textContent.includes("6: sand"));
  assert.ok(geotopLayer.children[0].children[0].textContent.includes("stratigraphic unit 4050: Synthetic stratigraphic unit"));
  assert.ok(geotopLayer.children[1].children[0].textContent.includes("stratigraphic unit unavailable"));
  context.geotopFixture.geotop.stratigraphy[1][0]=9999;
  element("mode").onchange();
  const unknownStrat=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="geotop");
  assert.ok(unknownStrat.children[1].children[0].textContent.includes("stratigraphic unit 9999: untranslated"));
  element("mode").value="stratigraphy";element("mode").onchange();
  const stratLayer=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="geotop");
  assert.ok(stratLayer.children[0].children[0].textContent.includes("4050: Synthetic stratigraphic unit"));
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
  const regisLayer=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="regis");
  assert.ok(regisLayer.children[0].children[0].textContent.includes("T (kh*thickness, window) = 451 m2/day"));
  assert.ok(regisLayer.children[1].children[0].textContent.includes("c (thickness/kv, window) = 37.3 days"));
  assert.ok(!regisLayer.children[0].children[0].textContent.includes("c (thickness/kv"),
    "A missing sample at this position must not show the other layer's value.");
  assert.ok(!regisLayer.children[1].children[0].textContent.includes("T (kh*thickness"));
  assert.ok(regisLayer.children[2].children[0].textContent.includes("Transmissivity/resistance not calculated at this position"),
    "The main REGIS tooltip must still describe unclassified units, even without T/c.");
  const geotopWithRegis=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="geotop");
  const [withRegisTooltip,withoutRegisTooltip]=geotopWithRegis.children.map(g=>g.children[0].textContent);
  assert.ok(withRegisTooltip.includes("\nREGIS NUKRz1 (Kreftenheye Formation, aquifer)"),"REGIS info must start on a new line.");
  assert.ok(withRegisTooltip.includes("T (kh*thickness, window) = 451 m2/day"));
  assert.ok(!withRegisTooltip.includes("NUmv"),
    "An overlapping REGIS unit without a calculable transmissivity/resistance (e.g. maaiveld) must be excluded.");
  assert.ok(withoutRegisTooltip.includes("\nNo REGIS transmissivity/resistance resolved at this position/elevation."),
    "A GeoTOP voxel outside every REGIS layer's calculable elevation range must not guess an underlying unit.");
  context.geotopFixture.regis.layers[0].estimates={};
  element("mode").onchange();
  const noEstimates=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="regis");
  assert.ok(noEstimates.children[0].children[0].textContent.includes("Transmissivity/resistance not calculated at this position"));

  context.geotopFixture.geotop.cover_resistance={resistance:{units:"days",samples:[452,null]}};
  element("mode").onchange();
  const geotopWithCover=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="geotop");
  const [withCoverTooltip,withoutCoverTooltip]=geotopWithCover.children.map(g=>g.children[0].textContent);
  assert.ok(withCoverTooltip.includes("\nHolocene cover resistance (this position) = 452 d"));
  assert.ok(withoutCoverTooltip.includes("\nHolocene cover resistance (this position) = unavailable (incomplete Holocene kv coverage)"));
  const coverStrip=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="cover-resistance-profile");
  assert.equal(coverStrip.children.length,2,"One resistance profile bar per section position.");
  assert.ok(coverStrip.children[0].children[0].textContent.includes("452 d"));
  assert.ok(coverStrip.children[1].children[0].textContent.includes("unavailable (incomplete Holocene kv coverage)"));
  delete context.geotopFixture.geotop.cover_resistance;
  element("mode").onchange();
  const geotopWithoutCover=element("combined-chart").children[0].children.find(node=>node.attributes?.["data-source"]==="geotop");
  assert.ok(!geotopWithoutCover.children[0].children[0].textContent.includes("Holocene cover resistance"),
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

  // Progressive background auto-loading: once a line exists, geology, salinity, LHM, borehole
  // logs within the buffer and head measurements must each load without any button press, in
  // priority order, one resource at a time, resuming automatically as each step completes.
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
    coordinates_wgs84:[[4.46,52.26],[4.48,52.26]],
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
  assert.deepEqual(pipelineUrls(),["/api/section"],"Geology must load first, before salinity, LHM, borehole logs or heads.");
  assert.equal(element("load-heads").disabled,false,
    "Load buttons must stay clickable while a background resource is loading, to jump the queue.");
  assert.equal(element("load-salinity").disabled,false);
  assert.equal(element("load-lhm").disabled,false);
  assert.equal(element("analyze").disabled,false);
  assert.equal(element("undo").disabled,false,
    "The line must stay editable while background loading is in progress.");
  assert.equal(element("top").disabled,false);
  await tick(1000);
  assert.equal(vm.runInContext("report",context),context.sectionFixture,"Geology must load without a button press.");
  await tick(250);
  assert.deepEqual(pipelineUrls(),["/api/section","/api/salinity"],"Salinity must load next, before LHM, borehole logs or heads.");
  await tick(1000);
  assert.equal(vm.runInContext("salinityReport",context),context.salinityFixture);
  // Pressing Load LHM model while still waiting on the background queue must jump ahead
  // immediately rather than wait for geology/salinity-then-LHM ordering to reach it.
  const jumpedLhmClick=element("load-lhm").onclick();
  await flush();
  assert.deepEqual(pipelineUrls(),["/api/section","/api/salinity","/api/lhm-section"],
    "Clicking Load LHM model must start it immediately, ahead of the background queue's own turn.");
  await tick(1000);await jumpedLhmClick;
  assert.equal(vm.runInContext("lhmReport",context),context.lhmFixture);
  await tick(250);
  assert.deepEqual(pipelineUrls(),["/api/section","/api/salinity","/api/lhm-section","/api/borehole"],
    "Borehole lithology within the line buffer must load before head measurements; the background "+
    "queue's own turn for LHM must not re-request an already-loaded model (no duplicate lhm-section entry).");
  await tick(1000);
  assert.equal(vm.runInContext("boreReport.boreholes.length",context),1);
  assert.equal(vm.runInContext("boreReport.boreholes[0].id",context),"AUTO_BORE");
  await tick(250);
  assert.deepEqual(pipelineUrls(),["/api/section","/api/salinity","/api/lhm-section","/api/borehole","/api/heads"],
    "Head measurements must load last, completing the fully automatic background pipeline.");
  await tick(1000);
  assert.equal(vm.runInContext("headReport",context),context.fixture);
  const pipelineRequestCount=pipelineUrls().length;
  await tick(250);await tick(1000);
  assert.equal(pipelineUrls().length,pipelineRequestCount,
    "Once every resource is loaded, the background pipeline must stay idle and not repeat requests.");

  console.log("Viewer checks passed: map-first/background loading, opt-in salinity sites/grouping/retries/stale suppression, percentile overlays/boundaries/hatching/nodata/shared zoom, explicit errors.");
}

main().catch(error=>{console.error(error);process.exitCode=1;});
