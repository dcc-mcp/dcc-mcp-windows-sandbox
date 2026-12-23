use freefall_client_core::{backend::Input,plan::PlannedEvent,protocol::Mode};
use freefall_linux::x11::{X11,XTestInput};
use std::{io::{self,BufRead},time::Duration};

fn main()->Result<(),String>{
    assert_eq!(std::env::var("DISPLAY").as_deref(),Ok(":91"));
    assert!(std::path::Path::new("/run/.containerenv").exists());
    assert_eq!(std::fs::read_dir("/sys/class/net").unwrap().count(),1);
    let mut input=XTestInput::new(X11::connect()?)?;
    for line in io::stdin().lock().lines(){
        let keys:Vec<String>=serde_json::from_str(&line.unwrap()).map_err(|e|e.to_string())?;
        if keys.len()>64{return Err("unbounded keys".into());}
        for chord in keys {
            let chord=chord.to_lowercase();
            let combo=chord.split('+').collect::<Vec<_>>();
            let mut events=Vec::new();
            for key in &combo {events.push(PlannedEvent::KeyDown{key:key.to_string()});}
            for key in combo.iter().rev(){events.push(PlannedEvent::KeyUp{key:key.to_string()});}
            input.post(&events,Mode::Drive,None)?;
            std::thread::sleep(Duration::from_millis(22));
        }
        println!("ok");
    }
    Ok(())
}
