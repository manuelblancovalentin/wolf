# ===========================================================================
# WOLF layout summary -- OPT-IN, UNTESTED.
#
# This script has NOT yet been run in a live Innovus session. It is off by
# default and only runs when an environment sets
#     backend: {cadence-flowtool: {layout_summary: true}}
# It never runs inside the flow: WOLF starts it as a separate Innovus
# process after a stage has finished successfully, reading that stage's
# saved database read-only, so a failure here cannot affect the flow, the
# stage list, flow_sha, or any file the flow itself writes.
#
# Inputs (environment variables set by WOLF):
#   WOLF_LAYOUT_DB     the stage database to read (e.g. dbs/route.enc)
#   WOLF_LAYOUT_OUT    the JSON file to write (wolf.layout.<stage>.json)
#   WOLF_LAYOUT_STAGE  the stage name, recorded in the output
#   WOLF_LAYOUT_BINS   bins per side of the density grid (default 32)
#
# Output (schema wolf.layout-summary/v1): die and core boxes, a density
# grid (placed cell area / bin area, by cell center), and the bounding box
# of each top-level hierarchy block (the first segment of instance names).
# Every query that could fail is caught, and the failure is recorded in the
# output's "errors" list instead of aborting.
# ===========================================================================

proc wolf_ls_json_string {text} {
    return "\"[string map {\\ \\\\ \" \\\" \n \\n \r \\r \t \\t} $text]\""
}

proc wolf_ls_json_list {values} {
    return "\[[join $values ,]\]"
}

proc wolf_ls_box {raw} {
    # get_db may return {x1 y1 x2 y2} or {{x1 y1 x2 y2}}; flatten to 4 numbers.
    set flat [concat {*}$raw]
    while {[llength $flat] == 1} { set flat [concat {*}$flat] }
    if {[llength $flat] != 4} { error "not a box: $raw" }
    return $flat
}

proc wolf_ls_round {value} {
    return [format %.2f $value]
}

set wolf_ls_errors {}
set wolf_ls_db $::env(WOLF_LAYOUT_DB)
set wolf_ls_out $::env(WOLF_LAYOUT_OUT)
set wolf_ls_stage $::env(WOLF_LAYOUT_STAGE)
set wolf_ls_bins 32
if {[info exists ::env(WOLF_LAYOUT_BINS)] && [string is integer -strict $::env(WOLF_LAYOUT_BINS)]} {
    set wolf_ls_bins $::env(WOLF_LAYOUT_BINS)
}

read_db $wolf_ls_db

set die [wolf_ls_box [get_db current_design .bbox]]
lassign $die die_x1 die_y1 die_x2 die_y2

set core_json null
if {[catch {set core [wolf_ls_box [get_db current_design .core_bbox]]} message]} {
    lappend wolf_ls_errors "core_bbox: $message"
} else {
    set core_json [wolf_ls_json_list [lmap value $core {wolf_ls_round $value}]]
}

# Physical-only cells (fillers, decaps, tap cells) would push every bin
# toward 1.0 after filler insertion; leave them out when the attribute
# exists, and say so in the output either way.
set excludes_physical_only true
if {[catch {set insts [get_db insts -if {.is_physical_only == false}]} message]} {
    lappend wolf_ls_errors "is_physical_only filter: $message"
    set excludes_physical_only false
    set insts [get_db insts]
}

set bin_w [expr {($die_x2 - $die_x1) / double($wolf_ls_bins)}]
set bin_h [expr {($die_y2 - $die_y1) / double($wolf_ls_bins)}]
for {set index 0} {$index < $wolf_ls_bins * $wolf_ls_bins} {incr index} {
    set cell_area($index) 0.0
}

set names [get_db $insts .name]
set boxes [get_db $insts .bbox]
set areas [get_db $insts .area]
foreach name $names box $boxes area $areas {
    if {[catch {lassign [wolf_ls_box $box] x1 y1 x2 y2}]} { continue }
    set cx [expr {($x1 + $x2) / 2.0}]
    set cy [expr {($y1 + $y2) / 2.0}]
    set column [expr {int(($cx - $die_x1) / $bin_w)}]
    set row [expr {int(($cy - $die_y1) / $bin_h)}]
    if {$column < 0} { set column 0 } elseif {$column >= $wolf_ls_bins} { set column [expr {$wolf_ls_bins - 1}] }
    if {$row < 0} { set row 0 } elseif {$row >= $wolf_ls_bins} { set row [expr {$wolf_ls_bins - 1}] }
    set index [expr {$row * $wolf_ls_bins + $column}]
    if {[string is double -strict $area]} {
        set cell_area($index) [expr {$cell_area($index) + $area}]
    }
    set slash [string first / $name]
    if {$slash > 0} {
        set block [string range $name 0 [expr {$slash - 1}]]
        if {[info exists block_box($block)]} {
            lassign $block_box($block) bx1 by1 bx2 by2
            set block_box($block) [list \
                [expr {min($bx1, $x1)}] [expr {min($by1, $y1)}] \
                [expr {max($bx2, $x2)}] [expr {max($by2, $y2)}]]
            incr block_count($block)
        } else {
            set block_box($block) [list $x1 $y1 $x2 $y2]
            set block_count($block) 1
        }
    }
}

set bin_area [expr {$bin_w * $bin_h}]
set rows_json {}
for {set row 0} {$row < $wolf_ls_bins} {incr row} {
    set values {}
    for {set column 0} {$column < $wolf_ls_bins} {incr column} {
        set index [expr {$row * $wolf_ls_bins + $column}]
        lappend values [format %.4f [expr {$bin_area > 0 ? $cell_area($index) / $bin_area : 0.0}]]
    }
    lappend rows_json [wolf_ls_json_list $values]
}

set blocks_json {}
foreach block [lsort [array names block_box]] {
    lappend blocks_json "\{\"name\": [wolf_ls_json_string $block], \"instances\": $block_count($block), \"rect\": [wolf_ls_json_list [lmap value $block_box($block) {wolf_ls_round $value}]]\}"
}

set errors_json [wolf_ls_json_list [lmap message $wolf_ls_errors {wolf_ls_json_string $message}]]

set channel [open $wolf_ls_out.tmp w]
puts $channel "\{"
puts $channel "  \"schema\": \"wolf.layout-summary/v1\","
puts $channel "  \"stage\": [wolf_ls_json_string $wolf_ls_stage],"
puts $channel "  \"die\": [wolf_ls_json_list [lmap value $die {wolf_ls_round $value}]],"
puts $channel "  \"core\": $core_json,"
puts $channel "  \"density\": \{\"bins\": $wolf_ls_bins, \"bin_width\": [wolf_ls_round $bin_w], \"bin_height\": [wolf_ls_round $bin_h], \"excludes_physical_only\": $excludes_physical_only, \"rows\": [wolf_ls_json_list $rows_json]\},"
puts $channel "  \"blocks\": [wolf_ls_json_list $blocks_json],"
puts $channel "  \"errors\": $errors_json"
puts $channel "\}"
close $channel
file rename -force $wolf_ls_out.tmp $wolf_ls_out
exit
