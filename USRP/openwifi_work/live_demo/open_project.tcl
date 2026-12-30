# read only: nothing in the project can be changed by the demo
open_project -read_only $::env(XPR)
open_bd_design [get_files system.bd]
regenerate_bd_layout -quiet
