-- gallery_intake.scpt
--
-- Entry point for Gallery Intake: a photographer's download folder (selected in
-- Finder, or picked from a list of photo folders in Downloads) becomes an archive
-- folder on The Crate with the wedding's text file inside. The Python script shows
-- the dialogs (which wedding, venue name, delivery kind); this wrapper only runs it
-- and logs.
--
-- Usage:
--   Production:  osascript gallery_intake.scpt
--   Dry run:     osascript gallery_intake.scpt --dry-run
--
-- Stream Deck: dj-checker-button gallery_intake.scpt

on run argv
	set extraFlags to ""
	repeat with arg in argv
		if arg as text is "--dry-run" then set extraFlags to extraFlags & " --dry-run"
	end repeat
	set scriptDir to "/Users/paulburchfield/Documents/projects/dj-availability-checker"
	set logPath to "/tmp/bigfun-gallery-intake.log"
	set shellCmd to "cd " & quoted form of scriptDir & " && " & quoted form of (scriptDir & "/.venv/bin/python") & " -u gallery_intake.py button" & extraFlags & " >> " & quoted form of logPath & " 2>&1"
	try
		do shell script shellCmd
	on error errMsg number errNum
		if errNum is not -128 then
			display dialog "Gallery Intake did not finish. See " & logPath & return & return & errMsg with title "Gallery Intake" buttons {"OK"} default button 1 with icon stop
		end if
	end try
end run
