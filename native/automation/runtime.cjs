const {newVariant,newQuickJSWASMModuleFromVariant}=require("quickjs-emscripten-core")
const variant=require("@jitl/quickjs-wasmfile-release-sync").default
module.exports=()=>newQuickJSWASMModuleFromVariant(newVariant({...variant,importModuleLoader:async()=>require("@jitl/quickjs-wasmfile-release-sync/emscripten-module")},{
  wasmBinary:require("node:fs").readFileSync(__dirname+"/quickjs.wasm")
}))
