import AppKit
import Foundation

// Draw the app's two speech bubbles in an iconset at each native scale.
let root=URL(fileURLWithPath:CommandLine.arguments[1],isDirectory:true)
let dark=NSColor(srgbRed:0.057,green:0.335,blue:0.285,alpha:1)
let mint=NSColor(srgbRed:0.65,green:0.914,blue:0.788,alpha:1)
let paper=NSColor(srgbRed:1,green:0.998,blue:0.976,alpha:1)
func render(_ size:Int,_ filename:String)throws {
    let rep=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:size,pixelsHigh:size,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
    NSGraphicsContext.saveGraphicsState()
    let g=NSGraphicsContext(bitmapImageRep:rep)!
    NSGraphicsContext.current=g
    g.cgContext.scaleBy(x:CGFloat(size)/1024.0,y:CGFloat(size)/1024.0)
    g.shouldAntialias=true
    let tile=NSBezierPath(roundedRect:NSRect(x:100,y:100,width:824,height:824),xRadius:190,yRadius:190)
    NSGraphicsContext.saveGraphicsState()
    let shadow=NSShadow()
    shadow.shadowOffset=NSSize(width:0,height:-12)
    shadow.shadowBlurRadius=19
    shadow.shadowColor=NSColor(white:0,alpha:0.22)
    shadow.set()
    dark.setFill();tile.fill()
    NSGraphicsContext.restoreGraphicsState()
    NSGradient(starting:NSColor(srgbRed:0.126,green:0.483,blue:0.411,alpha:1),ending:dark)!.draw(in:tile,angle:-80)
    let back=NSBezierPath(roundedRect:NSRect(x:228,y:447,width:448,height:322),xRadius:124,yRadius:124)
    back.move(to:NSPoint(x:302,y:528));back.line(to:NSPoint(x:270,y:387));back.line(to:NSPoint(x:428,y:482));back.close()
    mint.setFill();back.fill()
    let p=NSBezierPath()
    p.move(to:NSPoint(x:481,y:626))
    p.curve(to:NSPoint(x:362,y:500),controlPoint1:NSPoint(x:401,y:626),controlPoint2:NSPoint(x:362,y:586))
    p.line(to:NSPoint(x:362,y:416))
    p.curve(to:NSPoint(x:481,y:302),controlPoint1:NSPoint(x:362,y:341),controlPoint2:NSPoint(x:407,y:302))
    p.line(to:NSPoint(x:618,y:302))
    p.line(to:NSPoint(x:750,y:235))
    p.line(to:NSPoint(x:728,y:324))
    p.curve(to:NSPoint(x:800,y:427),controlPoint1:NSPoint(x:778,y:345),controlPoint2:NSPoint(x:800,y:383))
    p.line(to:NSPoint(x:800,y:502))
    p.curve(to:NSPoint(x:672,y:626),controlPoint1:NSPoint(x:800,y:589),controlPoint2:NSPoint(x:757,y:626))
    p.close()
    dark.setStroke();p.lineJoinStyle = .round;p.lineWidth=66;p.stroke()
    paper.setFill();p.fill()
    dark.setFill()
    for x in [484,582,680] {NSBezierPath(ovalIn:NSRect(x:x-27,y:434,width:54,height:54)).fill()}
    NSGraphicsContext.restoreGraphicsState()
    try rep.representation(using:.png,properties:[:])!.write(to:root.appendingPathComponent(filename))
}
for n in [16,32,128,256,512] {
    try render(n,"icon_\(n)x\(n).png")
    try render(n*2,"icon_\(n)x\(n)@2x.png")
}
