-- Stream Deck: wake the Streamlit availability checker and open it once it has rendered.
-- Run through ~/bin/dj-checker-button wake_checker.scpt
set py to "/Users/paulburchfield/.local/share/dj-availability-checker/venv/bin/python"
set script_path to "/Users/paulburchfield/Documents/projects/dj-availability-checker/keep_awake.py"
try
	do shell script quoted form of py & " " & quoted form of script_path & " --open"
on error errMsg
	display dialog "Could not wake the availability checker." & return & return & errMsg with title "DJ Checker" buttons {"OK"} default button 1 with icon stop
	error number -128
end try
