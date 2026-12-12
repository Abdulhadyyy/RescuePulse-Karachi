import "@fontsource-variable/inter/index.css"
import type { Metadata } from "next"
import type { ReactNode } from "react"
import "leaflet/dist/leaflet.css"
import "./globals.css"

export const metadata:Metadata={title:"RescuePulse Karachi · Emergency coordination demo",description:"A simulated emergency journey across Karachi for an academic demonstration."}
export default function Layout({children}:{children:ReactNode}){
 return <html lang="en"><body>{children}</body></html>
}
